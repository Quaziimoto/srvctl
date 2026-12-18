"""The srvctl app: the live dashboard plus tabs for managing RAID and services."""

from __future__ import annotations

import curses
import re
from typing import List, Optional

from . import actions
from .actions import ActionFlow
from .collectors.blockdev import Eligibility, list_disks
from .collectors.raid import read_raid
from .config import AppConfig
from .forms import Checklist, Choice, TextField
from .raidplan import md_members
from .snapshot import is_root
from .tabs import (
    DISK_PREFIX,
    TAB_TITLES,
    TABS,
    Selection,
    TabView,
    clamp_offset,
    disks_view,
    errors_view,
    gentoo_view,
    raid_view,
    services_view,
)
from .tui import CTRL_C, Dashboard, Line

ESC = 27
ENTER_KEYS = (10, 13, curses.KEY_ENTER)
MIN_W, MIN_H = 80, 24
SPINNER = "|/-\\"
FLOW_TITLES = {
    "create": "Create a RAID array",
    "add": "Add a disk",
    "remove": "Remove a disk",
    "replace": "Replace a disk",
    "scrub": "Scrub an array",
    "restart": "Restart a service",
}
FIELD_LABELS = {"disks": "Disks", "level": "RAID level", "fs": "Filesystem", "mount": "Mount point",
                "disk": "New disk"}
TAB_HELP = {
    "raid": ["c         create an array from blank disks",
             "a         add a disk to the selected array",
             "x         remove the selected member",
             "R         replace the selected member",
             "s         scrub (check) the selected array",
             "j/k Up/Dn select"],
    "services": ["r         restart the selected service",
                 "j/k Up/Dn select"],
    "disks": ["j/k Up/Dn scroll"],
    "gentoo": ["j/k Up/Dn scroll"],
    "errors": ["j/k Up/Dn scroll"],
}
CANT_QUIT = "can't quit while steps run"
# Lines the executor itself writes when a step fails (command output is indented, so it never matches).
FAILURE_LINE = re.compile(r"^(step \d+ \(.*\) failed: |error: )")
FORM_HELP = "Tab next field \u00b7 Up/Dn change \u00b7 Space tick \u00b7 Enter show plan \u00b7 Esc cancel"


def fit_lines(lines: List[Line], visible: int, state: str) -> List[Line]:
    """Fit the action box. Running output keeps the newest lines; a plan keeps its title and
    its end (warnings, the confirm prompt and any message) and hides steps in between."""
    if len(lines) <= visible:
        return lines
    if state in ("running", "result"):
        return lines[-visible:]
    tail = visible - 2
    hidden = len(lines) - 1 - tail
    note = ("\u2026 %d line(s) hidden \u2014 make the terminal taller to see every step" % hidden, "warn")
    return lines[:1] + [note] + lines[-tail:]


def flow_lines(flow: ActionFlow, confirm_text: str, tick: int = 0) -> List[Line]:
    """What the action box shows for the flow's current state."""
    out: List[Line] = []
    if flow.state == "form" and flow.form is not None:
        for name in flow.form.names():
            widget = flow.form.widget(name)
            focused = name == flow.form.focus
            marker = "\u25b8 " if focused else "  "
            label = FIELD_LABELS.get(name, name)
            if isinstance(widget, Checklist):
                out.append((marker + label + "  (Space to tick)", "accent" if focused else ""))
                for index, (item, ok, reason) in enumerate(widget.items):
                    box = "[x]" if item in widget.chosen() else ("[ ]" if ok else " - ")
                    cursor = ">" if focused and index == widget.cursor else " "
                    text = "   %s %s %s%s" % (cursor, box, item, "" if ok else "   " + reason)
                    out.append((text, "sel" if focused and index == widget.cursor else ("" if ok else "dim")))
            elif isinstance(widget, Choice):
                out.append(("%s%-12s \u25c2 %s \u25b8" % (marker, label, widget.value),
                            "accent" if focused else ""))
            elif isinstance(widget, TextField):
                cursor = "_" if focused else ""
                out.append(("%s%-12s %s%s" % (marker, label, widget.value or ("" if focused else "(none)"), cursor),
                            "accent" if focused else ""))
        out.append(("", ""))
        out.append((FORM_HELP, "dim"))
        return out
    if flow.state == "message":
        out.extend((line, "") for line in flow.message.splitlines())
        out.append(("", ""))
        out.append(("Enter or Esc to close", "dim"))
        return out
    if flow.state in ("plan", "confirm"):
        for line in flow.plan_text.splitlines():
            out.append((line, "warn" if line.strip().startswith("!") else ""))
        out.append(("", ""))
        if flow.state == "plan":
            out.append(("Enter continue \u00b7 Esc cancel (nothing changes)", "dim"))
            return out
        tokens = flow.plan.confirm_tokens if flow.plan else []
        prompt = "Type %s to go ahead: " % " ".join(tokens) if tokens else "Go ahead? Type y: "
        out.append((prompt + confirm_text + "_", "accent"))
        if flow.message:
            out.append((flow.message, "warn"))
        out.append(("Enter confirm \u00b7 Esc cancel (nothing changes)", "dim"))
        return out
    if flow.state == "running":
        out.extend((line, "") for line in flow.lines)
        note = "stopping after the current step\u2026" if flow.stop_requested else "Ctrl-C stops after the current step"
        out.append(("%s running \u2014 %s" % (SPINNER[tick % len(SPINNER)], note), "warn"))
        if flow.message:
            out.append((flow.message, "dim"))
        return out
    if flow.state == "result":
        out.extend((line, "crit" if FAILURE_LINE.match(line) else "") for line in flow.lines)
        ok = flow.result is not None and flow.result.ok
        out.append(("", ""))
        out.append(("Done." if ok else "Not completed \u2014 see above.", "ok" if ok else "crit"))
        out.append(("Enter or Esc to close", "dim"))
    return out


class App(Dashboard):
    def __init__(self, cfg: AppConfig, refresh: Optional[float] = None, color: bool = True,
                 tab: str = "overview") -> None:
        super().__init__(cfg, refresh=refresh, color=color)
        self.tab = tab if tab in TABS else "overview"
        self.flow: Optional[ActionFlow] = None
        self.confirm_field = TextField(limit=80)
        self.selections = {name: Selection() for name in TABS}
        self.offsets = {name: 0 for name in TABS}
        self.eligibility: List[Eligibility] = []
        self.ticks = 0
        self.body_h = MIN_H - 3  # rows for tab content; updated on every draw

    # ------------------------------------------------------------ data
    def _refresh_disks(self) -> None:
        arrays = self.snapshot.raid if self.snapshot else []
        try:
            self.eligibility = list_disks(md_members=md_members(arrays))
        except Exception:  # a broken lsblk must not take the app down
            self.eligibility = []

    def _view(self, tab: str, width: int = MIN_W) -> TabView:
        snap = self.snapshot
        if snap is None:
            return TabView(lines=[("collecting\u2026", "dim")])
        if tab == "raid":
            return raid_view(snap, self.eligibility, width)
        if tab == "disks":
            return disks_view(snap, self.samples, self.cfg, width)
        if tab == "services":
            return services_view(snap, width)
        if tab == "gentoo":
            return gentoo_view(snap, width)
        if tab == "errors":
            return errors_view(snap, width)
        return TabView()

    def _services(self) -> List[str]:
        slow = self.snapshot.slow if self.snapshot else None
        return [e.name for e in slow.services.entries] if slow and slow.services.available else []

    # ------------------------------------------------------------ keys
    def handle_key(self, key: int) -> bool:
        """Return False to quit."""
        if key == curses.KEY_RESIZE:
            self._dirty = True
            return True
        self._dirty = True
        if self.flow is not None:
            self._flow_key(key)
            return True
        if key in (ord("q"), CTRL_C):
            return False
        if key == ESC:
            return True
        if ord("1") <= key <= ord(str(len(TABS))):
            self._switch(TABS[key - ord("1")])
            return True
        if key in (curses.KEY_RIGHT, curses.KEY_LEFT):
            step = 1 if key == curses.KEY_RIGHT else -1
            self._switch(TABS[(TABS.index(self.tab) + step) % len(TABS)])
            return True
        if key in (ord("?"), curses.KEY_F1) and self.tab != "overview":
            self._tab_help()
            return True
        if self.tab == "overview":
            return Dashboard._handle_key(self, key)
        self._tab_key(key)
        return True

    _handle_key = handle_key  # the dashboard loop calls _handle_key

    def _switch(self, tab: str) -> None:
        self.tab = tab
        if tab == "raid":
            self._refresh_disks()

    def _tab_key(self, key: int) -> None:
        view = self._view(self.tab)
        sel = self.selections[self.tab]
        moves = {curses.KEY_UP: -1, ord("k"): -1, curses.KEY_DOWN: 1, ord("j"): 1,
                 curses.KEY_PPAGE: -10, curses.KEY_NPAGE: 10}
        if key in moves:
            if view.items:
                sel.move(view, moves[key])
            else:
                self.offsets[self.tab] = clamp_offset(self.offsets[self.tab] + moves[key], len(view.lines),
                                                      self.body_h)
            return
        if key == curses.KEY_HOME:
            sel.key, sel.index = None, 0
            self.offsets[self.tab] = 0
            return
        if sel.key is None or sel.key in view.items:
            sel.sync(view)
        # A selected row that vanished keeps its key, so the action reports "no longer exists"
        # instead of quietly acting on the row that moved into its place.
        target = sel.key
        if self.tab == "raid":
            kind = {ord("c"): "create", ord("a"): "add", ord("x"): "remove", ord("R"): "replace",
                    ord("s"): "scrub"}.get(key)
            if kind is None:
                return
            if target and target.startswith(DISK_PREFIX):
                # A disk outside any array: create starts with it ticked; array actions ask for an array.
                disk = target[len(DISK_PREFIX):]
                self._open(kind, None)
                if kind == "create":
                    self._tick_disk(disk)
                return
            if kind in ("add", "scrub") and target:
                target = target.split(":")[0]
            if kind in ("remove", "replace") and target and ":" not in target:
                target = None
            if kind == "create":
                target = None
            self._open(kind, target)
        elif self.tab == "services" and key == ord("r"):
            self._open("restart", target)

    def _open(self, kind: str, target: Optional[str]) -> None:
        self._refresh_disks()
        self.confirm_field = TextField(limit=80)
        self.flow = ActionFlow(kind, target, self.snapshot.raid if self.snapshot else [], self.eligibility,
                               root=is_root(), services=self._services(), refresh=self._fresh_state)

    def _fresh_state(self):
        """Arrays and disks read again right now, for the check just before an action runs."""
        arrays = read_raid(root=is_root())
        return arrays, list_disks(md_members=md_members(arrays))

    def _tick_disk(self, name: str) -> None:
        flow = self.flow
        if flow is None or flow.state != "form" or flow.form is None:
            return
        disks = flow.form.widget("disks")
        for index, (label, ok, _reason) in enumerate(disks.items):
            if label == name and ok:
                disks.cursor = index
                disks.toggle()
                flow.sync_level()

    def _close_flow(self) -> None:
        finished = self.flow is not None and self.flow.state == "result"
        self.flow = None
        if finished:
            self._last_collect = 0.0
            self.worker.kick()
            self._refresh_disks()

    def _flow_key(self, key: int) -> None:
        flow = self.flow
        assert flow is not None
        if flow.state == "running":
            if key == CTRL_C:
                flow.request_stop()
            elif key == ord("q"):
                flow.message = CANT_QUIT
            return
        if flow.state == "result":
            # Only Enter/Esc close it: a leftover Ctrl-C from stopping must not hide the outcome.
            if key in ENTER_KEYS or key == ESC:
                self._close_flow()
            return
        if key in (ESC, CTRL_C):
            if flow.cancel():
                self._close_flow()
            return
        if flow.state == "message":
            if key in ENTER_KEYS:
                self._close_flow()
            return
        if flow.state == "plan":
            if key in ENTER_KEYS or key in (ord("y"), ord("Y")):
                flow.proceed()
                self.confirm_field = TextField(limit=80)
            return
        if flow.state == "confirm":
            if key in ENTER_KEYS:
                if flow.confirm(self.confirm_field.value):
                    flow.start()
                else:
                    self.confirm_field = TextField(limit=80)
            else:
                self.confirm_field.key(key)
            return
        if flow.state == "form":
            self._form_key(key)

    def _form_key(self, key: int) -> None:
        flow = self.flow
        assert flow is not None and flow.form is not None
        form = flow.form
        widget = form.widget(form.focus)
        if key in ENTER_KEYS:
            flow.submit_form()
            return
        if key == 9:
            form.next()
            return
        if key == getattr(curses, "KEY_BTAB", 353):
            form.prev()
            return
        if isinstance(widget, Checklist):
            if key in (curses.KEY_UP, curses.KEY_DOWN):
                widget.move(-1 if key == curses.KEY_UP else 1)
            elif key == ord(" "):
                widget.toggle()
                flow.sync_level()
        elif isinstance(widget, Choice):
            if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT, ord(" ")):
                widget.move(-1 if key in (curses.KEY_UP, curses.KEY_LEFT) else 1)
                if form.focus == "level":
                    flow.level_touched = True
        elif isinstance(widget, TextField):
            widget.key(key)

    def _tab_help(self) -> None:
        lines = ["%s tab" % TAB_TITLES[self.tab], ""] + TAB_HELP.get(self.tab, []) + [
            "", "1-6 / Left Right  switch tab", "q                 quit", "? / F1            this help"]
        if not is_root():
            lines += ["", "Not running as root: actions show their plan", "but need sudo to run."]
        self._show_box(lines)

    # ------------------------------------------------------------ draw
    def _tick(self) -> None:
        if self.flow is not None and self.flow.state in ("running", "result"):
            self.ticks += 1
            self._dirty = True

    def _draw(self) -> None:
        if not self.snapshot:
            return
        real = self.stdscr
        height, width = real.getmaxyx()
        if self.tab == "overview" and self.flow is None:
            try:
                self.stdscr = real.derwin(max(1, height - 1), width, 1, 0)
                Dashboard._draw(self)
            except curses.error:
                pass
            finally:
                self.stdscr = real
            self._draw_tabbar(width)
            real.noutrefresh()
            curses.doupdate()
            return
        real.erase()
        if width < MIN_W or height < MIN_H:
            self._addstr(height // 2, 0, "terminal too small (need at least %dx%d)" % (MIN_W, MIN_H), "warn")
            real.noutrefresh()
            curses.doupdate()
            return
        self._draw_tabbar(width)
        self._draw_tab(width, height)
        if self.flow is not None:
            self._draw_flow(width, height)
        real.noutrefresh()
        curses.doupdate()

    def _addstr(self, y: int, x: int, text: str, tag: str = "", win=None) -> None:
        win = win or self.stdscr
        h, w = win.getmaxyx()
        if 0 <= y < h and x < w:
            try:
                win.attrset(self._attr(tag))
                win.addnstr(y, x, text, max(0, w - x - 1))
                win.attrset(0)
            except curses.error:
                pass

    def _draw_tabbar(self, width: int) -> None:
        x = 0
        for index, name in enumerate(TABS):
            label = " %d %s " % (index + 1, TAB_TITLES[name])
            self._addstr(0, x, label, "sel" if name == self.tab else "dim")
            x += len(label) + 1
        who = "root" if is_root() else "read-only (no sudo)"
        self._addstr(0, max(x, width - len(who) - 2), who, "ok" if is_root() else "warn")

    def _draw_tab(self, width: int, height: int) -> None:
        view = self._view(self.tab, width - 2)
        sel = self.selections[self.tab]
        sel.sync(view)
        body_top, body_h = 2, height - 3
        self.body_h = body_h
        row = sel.row(view)
        offset = self.offsets[self.tab]
        if row is not None:
            if row < offset:
                offset = row
            elif row >= offset + body_h:
                offset = row - body_h + 1
            offset = max(0, offset)
        else:
            offset = clamp_offset(offset, len(view.lines), body_h)
        self.offsets[self.tab] = offset
        for i, (text, tag) in enumerate(view.lines[offset:offset + body_h]):
            selected = row is not None and offset + i == row
            self._addstr(body_top + i, 1, text.ljust(width - 3) if selected else text, "sel" if selected else tag)
        keys = {"raid": "c create  a add  x remove  R replace  s scrub",
                "services": "r restart"}.get(self.tab, "")
        footer = " q quit  1-6 tabs  j/k select  %s  ? help " % keys
        self._addstr(height - 1, 0, footer, "dim")

    def _draw_flow(self, width: int, height: int) -> None:
        flow = self.flow
        assert flow is not None
        lines = flow_lines(flow, self.confirm_field.value, self.ticks)
        box_w = min(width - 4, 100)
        box_h = min(height - 2, len(lines) + 4)
        top, left = (height - box_h) // 2, (width - box_w) // 2
        try:
            win = self.stdscr.derwin(box_h, box_w, top, left)
        except curses.error:
            return
        win.erase()
        win.attrset(self._attr("accent"))
        try:
            win.box()
        except curses.error:
            pass
        self._addstr(0, 2, " %s " % FLOW_TITLES.get(flow.kind, flow.kind), "accent", win)
        visible = box_h - 2
        for i, (text, tag) in enumerate(fit_lines(lines, visible, flow.state)):
            self._addstr(1 + i, 2, text[: box_w - 4], tag, win)
        win.noutrefresh()


def run_app(cfg: AppConfig, refresh: Optional[float] = None, color: bool = True, tab: str = "overview") -> None:
    App(cfg, refresh=refresh, color=color, tab=tab).run()
