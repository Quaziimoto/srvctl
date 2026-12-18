"""Full-screen, btop-style curses dashboard."""

from __future__ import annotations

import curses
import os
import time
from collections import deque
from typing import List, Optional, Tuple

from .art import MODEL_ART, PANEL_ART, graph, model_family, with_caption
from .checks import evaluate, overall
from .config import AppConfig
from .model import Alert, Snapshot, Workload
from .snapshot import SlowWorker, Snapshotter
from .util import (
    bar_chars,
    human_bytes,
    human_rate,
    human_uptime,
    make_bar,
    split_columns,
)

Panel = Tuple[str, int, int, int, int]  # name, x, y, w, h
Line = Tuple[str, str]  # text, colour tag

TITLES = {
    "cpu": "CPU",
    "memory": "Memory",
    "workloads": "AI / Virtualization",
    "network": "Network",
    "disk": "Disk / Inodes",
    "diskio": "Disk I/O",
    "services": "Services (systemd)",
    "security": "Security / Access",
    "sensors": "Sensors / Hardware",
    "processes": "Top processes",
    "alerts": "Alerts",
    "history": "History",
    "updates": "Patching",
    "journal": "Recent journal",
}

ICONS = {
    "cpu": "\u25c6",
    "memory": "\u25a4",
    "workloads": "\u25c8",
    "network": "\u21c5",
    "disk": "\u25a3",
    "diskio": "\u25a6",
    "services": "\u25cf",
    "security": "\u25c7",
    "sensors": "\u25c9",
    "processes": "\u25b8",
    "alerts": "!",
    "history": "\u223f",
    "updates": "\u21bb",
    "journal": "\u2261",
}

# A compact two-line block-font wordmark.  Only drawn on wide terminals with a
# Unicode locale; everything else falls back to the original one-line header.
LOGO = (
    "\u2588\u2580\u2580 \u2588\u2580\u2584 \u2588\u2591\u2588 \u2588\u2580\u2584\u2580\u2588 \u2588\u2580\u2588 \u2588\u2584\u2591\u2588",
    "\u2584\u2588\u2588 \u2588\u2580\u2584 \u2580\u2584\u2580 \u2588\u2591\u2580\u2591\u2588 \u2588\u2584\u2588 \u2588\u2591\u2580\u2588",
)
LOGO_WIDTH = 27

SORTS = ["cpu", "mem", "time", "pid"]

# Minimum text width a panel needs before we put art beside its content.
ART_MIN_TEXT = {
    "workloads": 34,
    "sensors": 34,
    "disk": 30,
    "security": 26,
    "services": 24,
}


def _split_row(x: int, y: int, w: int, h: int, specs: List[Tuple[str, float]]) -> List[Panel]:
    placements: List[Panel] = []
    cursor = x
    left = w
    for index, (name, fraction) in enumerate(specs):
        if index == len(specs) - 1:
            width = left
        else:
            width = max(0, int(w * fraction))
            left -= width
        placements.append((name, cursor, y, width, h))
        cursor += width
    return placements


def compute_layout(
    w: int, h: int, maximized: Optional[str] = None, header: int = 1
) -> List[Panel]:
    header = max(1, min(header, max(1, h - 2)))
    if maximized:
        return [(maximized, 0, header, w, max(1, h - header - 1))]
    body_h = h - header - 1
    if body_h < 6:
        return [("processes", 0, header, w, max(1, body_h))]
    if body_h < 18:
        top = min(6, max(4, body_h // 3))
        placements = _split_row(
            0, header, w, top, [("cpu", 0.5), ("memory", 0.5)]
        )
        placements.append(("processes", 0, header + top, w, body_h - top))
        return placements

    wide = w >= 110
    if wide:
        row1 = min(10, max(7, int(body_h * 0.30)))
        row2 = min(8, max(5, int(body_h * 0.24)))
        while row1 + row2 > body_h - 6:
            if row1 > 6:
                row1 -= 1
            elif row2 > 5:
                row2 -= 1
            else:
                break
        bottom = max(3, body_h - row1 - row2)
        placements = _split_row(
            0, header, w, row1,
            [("cpu", 0.34), ("memory", 0.28), ("workloads", 0.38)],
        )
        placements += _split_row(
            0, header + row1, w, row2,
            [("disk", 0.24), ("diskio", 0.14), ("network", 0.20),
             ("services", 0.21), ("security", 0.21)],
        )
        placements += _bottom_row(0, header + row1 + row2, w, bottom, with_sensors=True)
        return placements

    row1 = min(8, max(6, int(body_h * 0.30)))
    row2 = min(7, max(5, int(body_h * 0.27)))
    row3 = min(7, max(4, int(body_h * 0.20)))
    while row1 + row2 + row3 > body_h - 6:
        if row3 > 5:
            row3 -= 1
        elif row2 > 5:
            row2 -= 1
        elif row1 > 5:
            row1 -= 1
        else:
            break
    bottom = max(3, body_h - row1 - row2 - row3)
    placements = _split_row(
        0, header, w, row1, [("cpu", 0.5), ("memory", 0.5)]
    )
    placements += _split_row(
        0, header + row1, w, row2,
        [("disk", 0.34), ("network", 0.33), ("workloads", 0.33)],
    )
    placements += _split_row(
        0, header + row1 + row2, w, row3,
        [("services", 0.34), ("security", 0.33), ("sensors", 0.33)],
    )
    placements += _bottom_row(0, header + row1 + row2 + row3, w, bottom)
    return placements


def _bottom_row(
    x: int, y: int, w: int, h: int, with_sensors: bool = False
) -> List[Panel]:
    proc_w = int(w * (0.36 if w >= 110 else 0.50))
    right_w = w - proc_w
    if right_w < 24:
        return [("processes", x, y, w, h)]
    proc_h = h
    placements: List[Panel] = []
    if with_sensors and h >= 10:
        proc_h = min(8, max(5, h // 2))
        placements.append(("sensors", x, y + proc_h, proc_w, h - proc_h))
    placements.insert(0, ("processes", x, y, proc_w, proc_h))
    alerts_h = min(5, max(3, h // 4))
    placements.append(("alerts", x + proc_w, y, right_w, alerts_h))
    rest = h - alerts_h
    if with_sensors and rest >= 12:
        journal_h = max(4, min(8, rest // 3))
        placements.append(("history", x + proc_w, y + alerts_h, right_w, rest - journal_h))
        placements.append(("journal", x + proc_w, y + h - journal_h, right_w, journal_h))
    elif rest >= 3:
        placements.append(("journal", x + proc_w, y + alerts_h, right_w, rest))
    return placements


def _sev(pct: float, warn: float, crit: float) -> str:
    if pct >= crit:
        return "crit"
    if pct >= warn:
        return "warn"
    return "ok"


def _cpu_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)


class Dashboard:
    def __init__(self, cfg: AppConfig, refresh: Optional[float] = None, color: bool = True) -> None:
        self.cfg = cfg
        self.refresh = max(0.5, min(60.0, refresh if refresh else cfg.refresh))
        self.use_color = color
        self.colors = False
        self.snapshotter = Snapshotter(cfg)
        self.worker = SlowWorker(self.snapshotter, cfg.slow_refresh)
        self.snapshot: Optional[Snapshot] = None
        self.focus = "cpu"
        self.names: List[str] = []
        self.proc_sort = "cpu"
        self.proc_filter = ""
        self.selected = 0
        self.proc_offset = 0
        self.journal_offset = 0
        self.maximized: Optional[str] = None
        self.paused = False
        self.utf8 = bar_chars()[0] == "\u2588"
        self.header_h = 1
        self._dirty = True
        self._last_collect = 0.0
        self.history = {
            key: deque(maxlen=400) for key in ("cpu", "mem", "net", "temp", "io")
        }

    # ---------------------------------------------------------------- setup
    def run(self) -> None:
        os.environ.setdefault("ESCDELAY", "25")
        curses.wrapper(self._main)

    def _main(self, stdscr) -> None:
        self.stdscr = stdscr
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.keypad(True)
        self._init_colors()
        self.snapshotter.fast()
        time.sleep(0.25)
        self.snapshot = self.snapshotter.fast()
        self._record(self.snapshot)
        self.worker.start()
        try:
            while True:
                now = time.monotonic()
                if not self.paused and now - self._last_collect >= self.refresh:
                    self.snapshot = self.snapshotter.fast()
                    self.snapshot.slow = self.worker.get()
                    self._record(self.snapshot)
                    self._last_collect = now
                    self._dirty = True
                if self._dirty:
                    self._draw()
                    self._dirty = False
                stdscr.timeout(150)
                key = stdscr.getch()
                if key == -1:
                    continue
                if not self._handle_key(key):
                    break
        finally:
            self.worker.stop()

    def _record(self, snap: Snapshot) -> None:
        hist = self.history
        hist["cpu"].append(snap.cpu.total)
        mem = snap.mem
        hist["mem"].append((mem.used / mem.total * 100.0) if mem.total else 0.0)
        real = [item for item in snap.ifaces if item.name != "lo"]
        hist["net"].append(sum(item.rx_bps + item.tx_bps for item in real))
        hist["io"].append(sum(item.read_bps + item.write_bps for item in snap.diskio))
        if snap.sensors.max_temp is not None:
            hist["temp"].append(snap.sensors.max_temp)

    def _graph_lines(
        self, key: str, width: int, rows: int, top=100.0, tag: str = "ok", grade: bool = False
    ) -> List[Line]:
        if rows <= 0 or width <= 4:
            return []
        values = list(self.history[key])
        lines = graph(values, width, rows, top=top, utf8=self.utf8)
        out: List[Line] = []
        for index, text in enumerate(lines):
            row_tag = tag
            if grade:
                floor = (rows - 1 - index) / float(rows) * 100.0
                row_tag = "crit" if floor >= 75 else ("warn" if floor >= 45 else tag)
            out.append((text, row_tag))
        return out

    def _init_colors(self) -> None:
        if not self.use_color or not curses.has_colors():
            return
        try:
            curses.start_color()
            try:
                curses.use_default_colors()
                background = -1
            except curses.error:
                background = curses.COLOR_BLACK
            curses.init_pair(1, curses.COLOR_CYAN, background)
            curses.init_pair(2, curses.COLOR_GREEN, background)
            curses.init_pair(3, curses.COLOR_YELLOW, background)
            curses.init_pair(4, curses.COLOR_RED, background)
            curses.init_pair(5, curses.COLOR_WHITE, background)
            curses.init_pair(6, curses.COLOR_MAGENTA, background)
            curses.init_pair(7, curses.COLOR_BLUE, background)
            self.colors = True
        except curses.error:
            self.colors = False

    def _attr(self, tag: str) -> int:
        if tag == "sel":
            return curses.A_REVERSE
        if not self.colors:
            return curses.A_BOLD if tag in ("accent", "warn", "crit", "vm", "ai") else 0
        pair = {
            "accent": 1,
            "ok": 2,
            "warn": 3,
            "crit": 4,
            "dim": 5,
            "mag": 6,
            "ai": 6,
            "vm": 7,
        }.get(tag, 0)
        attr = curses.color_pair(pair) if pair else 0
        if tag in ("accent", "warn", "crit", "vm", "ai"):
            attr |= curses.A_BOLD
        return attr

    # ------------------------------------------------------------------ keys
    def _handle_key(self, key: int) -> bool:
        if key in (ord("q"), 27):
            return False
        if key == ord("p"):
            self.paused = not self.paused
            self._dirty = True
        elif key in (ord("+"), ord("=")):
            self.refresh = min(60.0, self.refresh + 0.5)
            self._dirty = True
        elif key in (ord("-"), ord("_")):
            self.refresh = max(0.5, self.refresh - 0.5)
            self._dirty = True
        elif key == ord("r"):
            self._last_collect = 0.0
            self.worker.kick()
            self._dirty = True
        elif key == ord("s"):
            self.proc_sort = SORTS[(SORTS.index(self.proc_sort) + 1) % len(SORTS)]
            self.selected = self.proc_offset = 0
            self._dirty = True
        elif key == ord("/"):
            value = self._prompt(" filter processes: ")
            self.proc_filter = value
            self.selected = self.proc_offset = 0
            self._dirty = True
        elif key == ord("e"):
            self.maximized = None if self.maximized else self.focus
            self._dirty = True
        elif key in (9, getattr(curses, "KEY_BTAB", 353)):
            self._cycle_focus(-1 if key != 9 else 1)
            self._dirty = True
        elif key in (curses.KEY_UP, ord("k")):
            self._scroll(-1)
            self._dirty = True
        elif key in (curses.KEY_DOWN, ord("j")):
            self._scroll(1)
            self._dirty = True
        elif key == curses.KEY_PPAGE:
            self._scroll(-10)
            self._dirty = True
        elif key == curses.KEY_NPAGE:
            self._scroll(10)
            self._dirty = True
        elif key == curses.KEY_HOME:
            if self.focus == "processes":
                self.selected = self.proc_offset = 0
            elif self.focus == "journal":
                self.journal_offset = 0
            self._dirty = True
        elif key == curses.KEY_END:
            if self.focus == "journal" and self.snapshot and self.snapshot.slow:
                self.journal_offset = max(0, len(self.snapshot.slow.journal.lines) - 1)
            self._dirty = True
        elif key in (curses.KEY_RESIZE,):
            self._dirty = True
        elif key in (curses.KEY_F1, ord("?")):
            self._help()
            self._dirty = True
        return True

    def _cycle_focus(self, step: int) -> None:
        if not self.names:
            return
        try:
            index = self.names.index(self.focus)
        except ValueError:
            index = 0
        self.focus = self.names[(index + step) % len(self.names)]

    def _scroll(self, delta: int) -> None:
        if not self.snapshot:
            return
        if self.focus == "processes":
            total = len(self._filtered_procs())
            if total:
                self.selected = max(0, min(total - 1, self.selected + delta))
        elif self.focus == "journal":
            lines = 0
            if self.snapshot.slow:
                lines = len(self.snapshot.slow.journal.lines)
            self.journal_offset = max(0, min(max(0, lines - 1), self.journal_offset + delta))

    def _prompt(self, label: str) -> str:
        height, width = self.stdscr.getmaxyx()
        self.stdscr.timeout(-1)
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        try:
            curses.echo()
            self.stdscr.move(height - 1, 0)
            self.stdscr.clrtoeol()
            self.stdscr.addnstr(height - 1, 0, label, max(0, width - 2))
            x = min(len(label), max(0, width - 2))
            raw = self.stdscr.getstr(height - 1, x, 40)
            value = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        except (curses.error, KeyboardInterrupt):
            value = ""
        finally:
            curses.noecho()
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            self.stdscr.timeout(150)
        return value.strip()

    def _help(self) -> None:
        lines = [
            "srvctl keys",
            "",
            "q / Esc   quit",
            "p         pause refresh",
            "r         refresh now (fast + slow)",
            "+ / -     change refresh interval",
            "Tab       move focus between panels",
            "j / k     select processes or scroll journal",
            "PgUp/PgDn scroll faster",
            "s         cycle process sort (cpu/mem/time/pid)",
            "/         filter processes",
            "e         maximise focused panel (full process table)",
            "? / F1    this help",
            "",
            "Workloads (VMs + AI) are auto-detected from qemu,",
            "libvirt, ollama, llama.cpp and vLLM processes.",
            "Ollama models and hwmon temperatures are listed",
            "when available; md RAID arrays appear under Disk.",
            "Slow checks (services, journal, dnf, security)",
            "refresh every %ds in the background." % int(self.cfg.slow_refresh),
        ]
        height, width = self.stdscr.getmaxyx()
        box_h = min(height - 2, len(lines) + 4)
        box_w = min(width - 2, 62)
        top = max(0, (height - box_h) // 2)
        left = max(0, (width - box_w) // 2)
        try:
            win = curses.newwin(box_h, box_w, top, left)
            win.erase()
            win.box()
            for idx, text in enumerate(lines[: box_h - 2]):
                win.addnstr(1 + idx, 2, text, max(0, box_w - 4))
            win.noutrefresh()
            curses.doupdate()
            win.getch()
            del win
        except curses.error:
            pass

    # ------------------------------------------------------------------ draw
    def _draw(self) -> None:
        if not self.snapshot:
            return
        stdscr = self.stdscr
        stdscr.erase()
        height, width = stdscr.getmaxyx()
        if width < 40 or height < 10:
            message = "terminal too small (need at least 40x10)"
            try:
                stdscr.addnstr(height // 2, max(0, (width - len(message)) // 2), message, width - 1)
                stdscr.refresh()
            except curses.error:
                pass
            return

        alerts = evaluate(self.snapshot, self.cfg)
        self.header_h = self._header_height(width, height)
        self._draw_header(width, alerts)
        placements = compute_layout(width, height, self.maximized, self.header_h)
        self.names = [panel[0] for panel in placements]
        if self.focus not in self.names:
            self.focus = self.names[0]
        for placement in placements:
            name = placement[0]
            inner_w = max(0, placement[3] - 2)
            inner_h = max(0, placement[4] - 2)
            art = self._panel_art(name)
            art_pos = None
            if art:
                art_w = max(len(line) for line in art[0])
                art_h = len(art[0])
                if inner_w - art_w - 2 >= ART_MIN_TEXT.get(name, 32) and inner_h >= art_h:
                    content = self._content(name, inner_w - art_w - 2, inner_h, alerts)
                    art_pos = (inner_w - art_w, max(0, (inner_h - art_h) // 2))
                else:
                    content = self._content(name, inner_w, inner_h, alerts)
                    if len(content) + art_h + 1 <= inner_h and art_w <= inner_w:
                        art_pos = ((inner_w - art_w) // 2, inner_h - art_h)
            else:
                content = self._content(name, inner_w, inner_h, alerts)
            self._draw_panel(
                placement, content, name == self.focus, art if art_pos else None, art_pos
            )
        self._draw_footer(width, height)
        stdscr.noutrefresh()
        curses.doupdate()

    def _header_height(self, width: int, height: int) -> int:
        if self.utf8 and width >= 100 and height >= 26:
            return 3
        return 1

    def _draw_header(self, width: int, alerts: List[Alert]) -> None:
        assert self.snapshot is not None
        system = self.snapshot.system
        chrony = self.snapshot.slow.chrony if self.snapshot.slow else "n/a"
        if self.snapshot.slow is None:
            status = "..."
            tag = "dim"
        else:
            status = overall(alerts)
            tag = {"OK": "ok", "WARN": "warn", "CRIT": "crit"}[status]
        right = " %s %s " % (status, time.strftime("%H:%M:%S"))

        if self.header_h >= 3:
            try:
                self.stdscr.attrset(self._attr("accent") | curses.A_BOLD)
                for index, logo in enumerate(LOGO):
                    self.stdscr.addnstr(index, 1, logo, LOGO_WIDTH)
                info_x = LOGO_WIDTH + 3
                room = max(0, width - info_x - len(right) - 1)
                virt = system.virtualization or "unknown"
                top = "%s  %s  %s" % (system.hostname, system.os_name, virt)
                self.stdscr.attrset(self._attr("dim"))
                self.stdscr.addnstr(0, info_x, top, room)
                detail = "up %s  load %.2f %.2f %.2f  chrony %s" % (
                    human_uptime(system.uptime),
                    system.load1,
                    system.load5,
                    system.load15,
                    chrony,
                )
                if self.paused:
                    detail += "  PAUSED"
                self.stdscr.addnstr(1, info_x, detail, max(0, width - info_x - 1))
                self.stdscr.attrset(self._attr(tag))
                self.stdscr.addnstr(0, max(0, width - len(right)), right, len(right) - 1)
                self.stdscr.attrset(self._attr("dim"))
                self.stdscr.addnstr(2, 0, "\u2500" * max(0, width - 1), max(0, width - 1))
                self.stdscr.attrset(0)
            except curses.error:
                pass
            return

        left = " srvctl  %s  %s  up %s  load %.2f %.2f %.2f  chrony %s" % (
            system.hostname,
            system.os_name,
            human_uptime(system.uptime),
            system.load1,
            system.load5,
            system.load15,
            chrony,
        )
        if self.paused:
            left += "  PAUSED"
        try:
            self.stdscr.attrset(self._attr("dim"))
            self.stdscr.addnstr(0, 0, left, max(0, width - 1))
            x = max(0, width - len(right))
            self.stdscr.attrset(self._attr(tag))
            self.stdscr.addnstr(0, x, right, len(right) - 1)
            self.stdscr.attrset(0)
        except curses.error:
            pass

    def _draw_footer(self, width: int, height: int) -> None:
        info = " q quit  p pause  r refresh  tab focus  j/k scroll  s sort:%s  / filter  e expand  +/- %.1fs  ? help " % (
            self.proc_sort,
            self.refresh,
        )
        if self.proc_filter:
            info += " [filter: %s]" % self.proc_filter
        try:
            self.stdscr.attrset(self._attr("dim"))
            self.stdscr.move(height - 1, 0)
            self.stdscr.clrtoeol()
            self.stdscr.addnstr(height - 1, 0, info, max(0, width - 1))
            self.stdscr.attrset(0)
        except curses.error:
            pass

    def _draw_panel(
        self,
        placement: Panel,
        content: List[Line],
        focused: bool,
        art=None,
        art_pos=None,
    ) -> None:
        name, x, y, w, h = placement
        if w < 6 or h < 2:
            return
        try:
            win = self.stdscr.derwin(h, w, y, x)
        except curses.error:
            return
        win.erase()
        if h >= 3 and w >= 8:
            if self.utf8:
                tl, tr, bl, br, hz, vt = "\u256d", "\u256e", "\u2570", "\u256f", "\u2500", "\u2502"
            else:
                tl = tr = bl = br = "+"
                hz, vt = "-", "|"
            border = self._attr("accent" if focused else "dim")
            win.attrset(border)
            try:
                win.addnstr(0, 0, tl + hz * max(0, w - 2) + tr, w)
                for row in range(1, h - 1):
                    win.addch(row, 0, vt)
                    win.addch(row, w - 1, vt)
                win.addnstr(h - 1, 0, bl + hz * max(0, w - 2) + br, w)
            except curses.error:
                pass
            title = self._title(name)
            if self.utf8 and name in ICONS:
                title = "%s %s" % (ICONS[name], title)
            title = " %s " % title
            win.attrset(
                self._attr("accent" if focused else "dim")
                | (curses.A_BOLD if self.colors else 0)
            )
            try:
                win.addnstr(0, 2, title, max(0, w - 4))
            except curses.error:
                pass
            start, col, max_lines, max_width = 1, 1, h - 2, max(0, w - 2)
        else:
            start, col, max_lines, max_width = 0, 0, h, w
        for index, (text, tag) in enumerate(content[:max_lines]):
            win.attrset(self._attr(tag))
            try:
                win.addnstr(start + index, col, text, max_width)
            except curses.error:
                pass
        if art and art_pos and start == 1:
            lines, tag = art
            ax, ay = art_pos
            for index, text in enumerate(lines):
                row = start + ay + index
                if row >= h - 1:
                    break
                text = text.rstrip()
                lead = len(text) - len(text.lstrip())
                if not text.strip():
                    continue
                win.attrset(self._attr(tag))
                try:
                    win.addnstr(row, col + ax + lead, text[lead:], max(0, max_width - ax - lead))
                except curses.error:
                    pass
        win.noutrefresh()

    def _title(self, name: str) -> str:
        title = TITLES.get(name, name)
        if name == "processes":
            if self.maximized == "processes":
                title = "Processes [%s] full" % self.proc_sort
            else:
                title = "Top %d processes [%s]" % (self.cfg.process_rows, self.proc_sort)
        elif name == "workloads" and self.snapshot:
            report = self.snapshot.workloads
            title += " %dv/%da" % (len(report.vms), len(report.ai))
            if self.snapshot.ai.loaded:
                name = self._short_model(self.snapshot.ai.loaded[0].name, 24).split(":")[0]
                title += "  %s %s" % ("\u25b6" if self.utf8 else ">", name)
        elif name == "sensors" and self.snapshot and self.snapshot.sensors.max_temp is not None:
            title += "  max %.0f%s" % (
                self.snapshot.sensors.max_temp,
                "\u00b0C" if self.utf8 else "C",
            )
        elif name == "journal" and self.snapshot and self.snapshot.slow:
            title += " (%s, errors)" % self.snapshot.slow.journal.window
        return title

    # --------------------------------------------------------------- content
    def _content(self, name: str, width: int, height: int, alerts: List[Alert]) -> List[Line]:
        assert self.snapshot is not None
        if name == "cpu":
            return self._cpu_content(width, height)
        if name == "memory":
            return self._memory_content(width, height)
        if name == "workloads":
            return self._workloads_content(width, height)
        if name == "disk":
            return self._disk_content(width, height)
        if name == "diskio":
            return self._diskio_content(width, height)
        if name == "network":
            return self._network_content(width, height)
        if name == "services":
            return self._services_content(width, height)
        if name == "security":
            return self._security_content(width, height)
        if name == "sensors":
            return self._sensors_content(width, height)
        if name == "alerts":
            return self._alerts_content(width, height, alerts)
        if name == "updates":
            return self._updates_content(height)
        if name == "journal":
            return self._journal_content(width, height)
        if name == "processes":
            return self._process_content(width, height)
        if name == "history":
            return self._history_content(width, height)
        return [("", "")]

    def _history_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        snap = self.snapshot
        mem = snap.mem
        mem_pct = (mem.used / mem.total * 100.0) if mem.total else 0.0
        net_now = self.history["net"][-1] if self.history["net"] else 0.0
        net_peak = max(list(self.history["net"])[-width:] + [0.0])
        io_now = self.history["io"][-1] if self.history["io"] else 0.0
        io_peak = max(list(self.history["io"])[-width:] + [0.0])
        span = int(len(list(self.history["cpu"])[-width:]) * self.refresh)
        sections = [
            ("cpu", "CPU %5.1f%%" % snap.cpu.total, 100.0, "ok", True),
            ("mem", "Memory %4.1f%%" % mem_pct, 100.0, "mag", True),
            ("net", "Network %s  peak %s" % (human_rate(net_now), human_rate(net_peak)), None, "accent", False),
            ("io", "Disk I/O %s  peak %s" % (human_rate(io_now), human_rate(io_peak)), None, "vm", False),
        ]
        # Drop the least important graphs when the panel is short.
        while sections and height < len(sections) * 3:
            sections.pop()
        if not sections:
            return []
        rows_each = height // len(sections) - 1
        extra = height - (rows_each + 1) * len(sections)
        lines: List[Line] = []
        for index, (key, label, top, tag, grade) in enumerate(sections):
            rows = rows_each + (1 if index < extra else 0)
            note = "last %ds" % span if index == 0 else ""
            head = label + " " * max(1, width - len(label) - len(note)) + note
            lines.append((head[:width], "dim"))
            lines += self._graph_lines(key, width, rows, top=top, tag=tag, grade=grade)
        return lines[:height]

    def _cpu_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        cpu = self.snapshot.cpu
        th = self.cfg.thresholds
        lines: List[Line] = []
        bar_width = max(5, min(16, width - 28))
        lines.append(
            (
                "Total  %s %5.1f%%" % (make_bar(cpu.total, bar_width), cpu.total),
                _sev(cpu.total, th.cpu_warn, th.cpu_crit),
            )
        )
        if cpu.per_core:
            dense = width < 44 or height < 6
            if dense:
                # Small terminals: compact core percentages, wrapped into rows.
                per_line = max(1, (width - 7) // 3)
                tokens = ["%2.0f" % value for value in cpu.per_core]
                first = True
                for start in range(0, len(tokens), per_line):
                    chunk = " ".join(tokens[start:start + per_line])
                    prefix = "cores% " if first else "       "
                    lines.append((prefix + chunk, "dim"))
                    first = False
            elif len(cpu.per_core) > 8:
                cells = ["C%-2d %2.0f%%" % (index, value) for index, value in enumerate(cpu.per_core)]
                lines.extend((text, "") for text in split_columns(cells, max(10, width), gap=1))
            else:
                core_bar = max(4, min(8, (width - 12) // 4))
                cells = [
                    "C%-2d %s %3.0f%%" % (index, make_bar(value, core_bar), value)
                    for index, value in enumerate(cpu.per_core)
                ]
                lines.extend((text, "") for text in split_columns(cells, max(10, width)))
        freq = ("%.2fGHz" % (cpu.freq_mhz / 1000.0)) if cpu.freq_mhz else "n/a"
        lines.append(
            (
                "load %.2f %.2f %.2f  procs %d r  freq %s"
                % (self.snapshot.system.load1, self.snapshot.system.load5, self.snapshot.system.load15, cpu.procs_running, freq),
                "dim",
            )
        )
        states = " ".join(
            "%s%d" % (state, self.snapshot.proc_counts[state])
            for state in "RSDZT"
            if self.snapshot.proc_counts.get(state)
        )
        if states:
            lines.append(("proc states " + states, "dim"))
        if cpu.psi is not None:
            lines.append(("PSI cpu %.1f%%" % cpu.psi, _sev(cpu.psi, th.psi_cpu_warn, th.psi_cpu_crit)))
        top = sorted(self.snapshot.procs, key=lambda item: -item.cpu)[:2]
        if top:
            text = "Top: " + "  ".join("%s %.0f%%" % (item.name[:12], item.cpu) for item in top)
            lines.append((text, "dim"))
        lines += self._graph_lines("cpu", width, min(10, height - len(lines)), grade=True)
        return lines[: max(1, height)]

    def _memory_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        mem = self.snapshot.mem
        th = self.cfg.thresholds
        used_pct = (mem.used / mem.total * 100.0) if mem.total else 0.0
        swap_pct = (mem.swap_used / mem.swap_total * 100.0) if mem.swap_total else 0.0
        bar_width = max(5, min(16, width - 32))
        lines: List[Line] = [
            (
                "RAM  %s %3.0f%%  %s/%s"
                % (make_bar(used_pct, bar_width), used_pct, human_bytes(mem.used), human_bytes(mem.total)),
                _sev(used_pct, th.mem_warn, th.mem_crit),
            ),
            (
                "cache %s  avail %s  dirty %s"
                % (human_bytes(mem.cached), human_bytes(mem.available), human_bytes(mem.dirty)),
                "dim",
            ),
        ]
        if mem.total and width >= 24:
            # Stacked composition bar: used | cache | free
            mix_w = max(8, min(30, width - 5))
            used_n = int(round(mem.used / float(mem.total) * mix_w))
            cache_n = int(round(min(mem.cached, mem.total - mem.used) / float(mem.total) * mix_w))
            free_n = max(0, mix_w - used_n - cache_n)
            if self.utf8:
                bar = "\u2588" * used_n + "\u2592" * cache_n + "\u2591" * free_n
            else:
                bar = "#" * used_n + "+" * cache_n + "." * free_n
            lines.append(("mix  " + bar, "mag"))
        if mem.swap_total:
            lines.append(
                (
                    "Swap %s %3.0f%%  %s/%s"
                    % (make_bar(swap_pct, bar_width), swap_pct, human_bytes(mem.swap_used), human_bytes(mem.swap_total)),
                    _sev(swap_pct, th.swap_warn, th.swap_crit),
                )
            )
            if mem.swap_in or mem.swap_out:
                lines.append(
                    ("swap in %s out %s" % (human_rate(mem.swap_in), human_rate(mem.swap_out)), "dim")
                )
        else:
            lines.append(("Swap none", "dim"))
        if mem.psi is not None:
            lines.append(("PSI mem %.1f%%" % mem.psi, _sev(mem.psi, th.psi_mem_warn, th.psi_mem_crit)))
        if mem.psi_io is not None:
            lines.append(("PSI io %.1f%%" % mem.psi_io, _sev(mem.psi_io, th.psi_io_warn, th.psi_io_crit)))
        system = self.snapshot.system
        if system.fd_max:
            limit = "unlimited" if system.fd_max >= 1 << 40 else format(system.fd_max, ",")
            lines.append(("fds %s / %s" % (format(system.fd_used, ","), limit), "dim"))
        top = sorted(self.snapshot.procs, key=lambda item: -item.rss)[:2]
        if top:
            lines.append(
                (
                    "Top: " + "  ".join("%s %s" % (item.name[:10], human_bytes(item.rss)) for item in top),
                    "dim",
                )
            )
        lines += self._graph_lines("mem", width, min(10, height - len(lines)), tag="mag", grade=True)
        return lines[: max(1, height)]

    def _workload_line(self, item: Workload, width: int) -> str:
        label = item.name
        if item.kind == "ai" and item.detail:
            label = "%s:%s" % (item.name, item.detail)
        kind = "VM " if item.kind == "vm" else "AI "
        bullet = "\u25cf" if self.utf8 else "*"
        rss = human_bytes(item.rss)
        if width >= 40:
            name_w = max(10, min(20, width - 28))
            text = "%s %s%-*s %s %3.0f%% %6s" % (
                bullet,
                kind,
                name_w,
                label[:name_w],
                make_bar(item.cpu, 6),
                item.cpu,
                rss,
            )
        elif width >= 28:
            name_w = max(6, width - 22)
            text = "%s %s%-*s %4.0f%% %6s" % (
                bullet,
                kind,
                name_w,
                label[:name_w],
                item.cpu,
                rss,
            )
        else:
            name_w = max(3, width - 11)
            text = "%s %s%-*s %3.0f%%" % (
                bullet,
                kind,
                name_w,
                label[:name_w],
                item.cpu,
            )
        return text

    def _workload_tag(self, item: Workload) -> str:
        if item.cpu >= 90:
            return "crit"
        if item.cpu >= 50:
            return "warn"
        return "vm" if item.kind == "vm" else "ai"

    def _workloads_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        report = self.snapshot.workloads
        ai = self.snapshot.ai
        vms = report.vms
        # Ollama's own server process is noise when we list its models below.
        procs = [w for w in report.ai if not (ai.available and w.name == "ollama" and not w.detail)]
        lines: List[Line] = []
        if vms or procs or report.containers:
            summary = "VMs %d  AI procs %d" % (len(vms), len(procs))
            if report.containers:
                summary += "  containers %d" % report.containers
            lines.append((summary, "accent"))
            for item in vms + procs:
                lines.append((self._workload_line(item, width), self._workload_tag(item)))
        if ai.available:
            head = "Ollama"
            if ai.version:
                head += " " + ai.version
            head += "  %d model(s)  %d loaded" % (len(ai.models), len(ai.loaded))
            lines.append((head[:width], "accent" if ai.loaded else "dim"))
            bullet = "\u25cf" if self.utf8 else "*"
            ring = "\u25cb" if self.utf8 else "o"
            for model in ai.loaded:
                name_w = max(8, width - 12)
                text = "%s %-*s %9s" % (bullet, name_w, self._short_model(model.name, name_w), model.size)
                lines.append((text[:width], "ai"))
                info = "  ".join(
                    part
                    for part in (
                        model.params,
                        model.quant,
                        model.processor,
                        ("ctx %d" % model.context) if model.context else "",
                        ("until %s" % model.until) if model.until and len(model.until) <= 8 else "",
                    )
                    if part
                )
                if info:
                    lines.append(("   " + info[: max(0, width - 3)], "dim"))
            loaded = {model.name for model in ai.loaded}
            idle = [model for model in ai.models if model.name not in loaded]
            room = height - len(lines)
            for index, model in enumerate(idle):
                if room <= 0:
                    break
                if room == 1 and index < len(idle) - 1:
                    lines.append(("  +%d more model(s)" % (len(idle) - index), "dim"))
                    break
                extra = model.params if model.params and width >= 40 else ""
                name_w = max(8, width - 10 - (len(extra) + 1 if extra else 0))
                text = "%s %-*s %s%7s" % (
                    ring, name_w, self._short_model(model.name, name_w),
                    (extra + " ") if extra else "", model.size,
                )
                lines.append((text[:width], "dim"))
                room -= 1
        elif not lines:
            lines.append(("no VM / AI workloads", "dim"))
            lines.append(("qemu, libvirt, ollama, llama.cpp", "dim"))
            lines.append(("and vLLM are auto-detected", "dim"))
        if report.virt_services and len(lines) < height:
            lines.append(("virt " + ", ".join(report.virt_services[:4]), "dim"))
        return lines[: max(1, height)]

    def _short_model(self, name: str, width: int) -> str:
        # "hf.co/Org/Model-GGUF:Q4_K_M" -> "Model-GGUF:Q4_K_M"
        if "/" in name:
            name = name.rsplit("/", 1)[-1]
        if name.endswith(":latest"):
            name = name[: -len(":latest")]
        if len(name) > width:
            name = name[: max(1, width - 1)] + ("\u2026" if self.utf8 else "~")
        return name

    def _panel_art(self, name: str):
        """Return (art lines, colour tag) for panels that get decoration."""
        if self.snapshot is None:
            return None
        if name == "workloads":
            return self._ai_art()
        if name == "sensors":
            return PANEL_ART["chip"], "accent"
        if name == "disk":
            return PANEL_ART["disk"], "dim"
        if name == "services":
            return PANEL_ART["gear"], "dim"
        if name == "security" and self.snapshot.slow is not None:
            sec = self.snapshot.slow.security
            good = sec.selinux == "Enforcing" and sec.firewall in ("running", "active", "nftables active")
            return PANEL_ART["lock"], "ok" if good else "warn"
        return None

    def _ai_art(self):
        snap = self.snapshot
        ai = snap.ai
        if ai.loaded:
            model = ai.loaded[0]
            key = model_family(model.name, model.family)
            base = self._short_model(model.name, 40).split(":")[0]
            sub = " ".join(part for part in (model.params, model.quant) if part)
            return with_caption(MODEL_ART[key], [base, sub or key]), "ai"
        runners = [w for w in snap.workloads.ai if w.detail]
        if runners:
            item = runners[0]
            key = model_family(item.detail, item.name)
            return with_caption(MODEL_ART[key], [item.detail, item.name]), "ai"
        if snap.workloads.vms:
            count = len(snap.workloads.vms)
            return with_caption(PANEL_ART["vm"], ["%d VM%s" % (count, "" if count == 1 else "s")]), "vm"
        if ai.available or snap.workloads.ai:
            return with_caption(MODEL_ART["sleep"], ["no model loaded"]), "dim"
        return None

    def _disk_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        th = self.cfg.thresholds
        full = width >= 44
        bar_width = max(4, min(12, width - (34 if full else 29)))
        include_io = "diskio" not in self.names and height >= 4
        lines: List[Line] = []
        mounts = self.snapshot.mounts
        limit = height - (2 if include_io else 0)
        if len(mounts) > limit and limit > 0:
            limit -= 1  # reserve a line for the "+N more" note
        for mount in mounts[: max(0, limit)]:
            name = mount.mount if len(mount.mount) <= 12 else mount.mount[:11] + "\u2026"
            inode = (" ino %.0f%%" % mount.inode_pct) if mount.inode_pct is not None and width >= 56 else ""
            ro = " ro" if mount.ro else ""
            if full:
                text = "%-12s %s %3.0f%% %s/%s%s%s" % (
                    name, make_bar(mount.pct, bar_width), mount.pct,
                    human_bytes(mount.used), human_bytes(mount.total), inode, ro,
                )
            else:
                name_w = max(6, min(12, width - 20))
                text = "%-*s %s %3.0f%% %s%s" % (
                    name_w, name[:name_w], make_bar(mount.pct, bar_width),
                    mount.pct, human_bytes(mount.used), ro,
                )
            lines.append((text, _sev(mount.pct, th.disk_warn, th.disk_crit)))
        if len(mounts) > limit and limit >= 0:
            lines.append(("+%d more filesystem(s)" % (len(mounts) - limit), "dim"))
        for array in self.snapshot.raid:
            if len(lines) >= height:
                break
            tag = "ok" if array.state == "active" else "warn"
            text = "%s %s %s %s %ddev" % (
                array.name,
                array.level,
                array.state,
                human_bytes(array.size) + "B" if array.size else "?",
                array.devices,
            )
            lines.append((text[:width], tag))
        if include_io and height >= 4:
            lines.append(("I/O  R/W", "dim"))
            for item in self.snapshot.diskio[: max(1, height - len(lines) - 1)]:
                lines.append(
                    (
                        "%-8s %s / %s  busy %.0f%%"
                        % (item.device, human_rate(item.read_bps), human_rate(item.write_bps), item.util),
                        _sev(item.util, 70, 90),
                    )
                )
        if not mounts:
            lines.append(("no filesystems found", "dim"))
        return lines

    def _diskio_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        lines: List[Line] = []
        for item in self.snapshot.diskio[: max(1, height)]:
            if width >= 30:
                lines.append(
                    (
                        "%-8s R %s W %s" % (item.device, human_rate(item.read_bps), human_rate(item.write_bps)),
                        "",
                    )
                )
                lines.append(
                    ("         iops %.0f/%.0f util %.0f%%" % (item.read_iops, item.write_iops, item.util), _sev(item.util, 70, 90))
                )
            else:
                lines.append(("%-8s %3.0f%%" % (item.device, item.util), _sev(item.util, 70, 90)))
        if not lines:
            lines.append(("no block devices", "dim"))
        return lines

    def _network_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        utf = make_bar(0, 1)[0] == "\u2591"
        up, down = ("\u2191", "\u2193") if utf else ("^", "v")
        lines: List[Line] = []
        ifaces = [item for item in self.snapshot.ifaces if item.state != "down"]
        down_ifaces = [item.name for item in self.snapshot.ifaces if item.state == "down"]
        for item in ifaces[: max(1, height - 2)]:
            text = "%-8s %-5s %s%s %s%s" % (
                item.name[:8],
                item.state[:5],
                up,
                human_rate(item.tx_bps),
                down,
                human_rate(item.rx_bps),
            )
            lines.append((text, ""))
            errs = item.rx_err + item.tx_err
            drops = item.rx_drop + item.tx_drop
            if errs or drops:
                lines.append(("         err %d drop %d" % (errs, drops), "warn"))
        tcp = self.snapshot.tcp
        lines.append(
            ("TCP e%d tw%d cw%d l%d" % (tcp.established, tcp.time_wait, tcp.close_wait, tcp.listen), "dim")
        )
        if down_ifaces and len(lines) < height:
            lines.append((("down " + " ".join(down_ifaces))[:width], "dim"))
        room = min(8, height - len(lines) - 1)
        if room >= 1:
            peak = max(list(self.history["net"])[-width:] + [0.0])
            lines.append(("traffic  peak %s" % human_rate(peak), "dim"))
            lines += self._graph_lines("net", width, room, top=None, tag="accent")
        return lines[: max(1, height)]

    def _services_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        slow = self.snapshot.slow
        if slow is None:
            return [("collecting\u2026", "dim")]
        services = slow.services
        if not services.available:
            return [("systemd unavailable", "dim")]
        bullet = "\u25cf" if make_bar(0, 1)[0] == "\u2591" else "*"
        lines: List[Line] = []
        if services.failed:
            lines.append(("failed %d: %s" % (len(services.failed), ", ".join(services.failed[:2])), "crit"))
        else:
            lines.append(("failed units: none", "ok"))
        for entry in services.watched[: max(1, height - 3)]:
            if entry.active == "failed":
                tag = "crit"
            elif entry.active == "active":
                tag = "ok"
            elif entry.load_state == "not-found":
                tag = "dim"
            else:
                tag = "warn"
            state = entry.active if entry.load_state != "not-found" else "not-found"
            lines.append(("%s %-10s %s" % (bullet, entry.name[:10], state), tag))
        if services.timers and len(lines) < height:
            timer, nxt = services.timers[0]
            lines.append(("timer %s %s" % (timer[:12], nxt[:16]), "dim"))
        return lines

    def _security_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        slow = self.snapshot.slow
        if slow is None:
            return [("collecting\u2026", "dim")]
        security = slow.security
        journal = slow.journal
        selinux_tag = "ok" if security.selinux == "Enforcing" else (
            "dim" if security.selinux in ("unavailable", "unknown") else "warn"
        )
        firewall_tag = "ok" if security.firewall in ("running", "active", "nftables active") else (
            "dim" if security.firewall in ("not installed", "unknown") else "warn"
        )
        lines: List[Line] = [
            ("SELinux  %s" % security.selinux, selinux_tag),
            ("Firewall %s" % security.firewall, firewall_tag),
            (
                "ssh fails %s  oom %s"
                % (
                    "?" if security.failed_ssh is None else security.failed_ssh,
                    "?" if journal.oom is None else journal.oom,
                ),
                "warn" if (security.failed_ssh or 0) >= self.cfg.thresholds.ssh_fail_warn else "dim",
            ),
            ("listening %d  failed units %d" % (security.listening, security.failed_units), "dim"),
            ("users %s" % (", ".join(security.users)[: max(4, width)] if security.users else "none"), "dim"),
        ]
        return lines[: max(1, height)]

    def _sensors_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        system = self.snapshot.system
        sensors = self.snapshot.sensors
        lines: List[Line] = [((system.cpu_model or "CPU")[:width], "")]
        topo = []
        if system.sockets > 1:
            topo.append("%d sockets" % system.sockets)
        if system.cores:
            topo.append("%d cores" % system.cores)
        if system.threads:
            topo.append("%d threads" % system.threads)
        if topo:
            lines.append((" / ".join(topo)[:width], "dim"))
        unit = "\u00b0C" if self.utf8 else "C"
        if sensors.temps:
            hottest = max(sensors.temps, key=lambda item: item.celsius)
            tag = "crit" if hottest.celsius >= 85 else ("warn" if hottest.celsius >= 70 else "ok")
            lines.append(
                (
                    ("max %.0f%s (%s)  avg %.0f%s"
                     % (hottest.celsius, unit, self._temp_label(hottest.label),
                        sensors.avg_temp or 0.0, unit))[:width],
                    tag,
                )
            )
            cells = [
                "%s %.0f%s" % (self._temp_label(item.label), item.celsius, unit)
                for item in sensors.temps
            ]
            packed = split_columns(cells, max(10, width), gap=1)
            room = height - len(lines)
            # Leave room for a temperature history graph when we can.
            if room >= len(packed) + 3:
                lines.extend((text, "") for text in packed)
            elif room > 0:
                lines.extend((text, "") for text in packed[:room])
            graph_rows = min(8, height - len(lines) - 1)
            if graph_rows >= 2:
                peak = max(list(self.history["temp"]) + [0.0])
                top = 100.0 if peak >= 60 else 60.0
                lines.append(("temp history (0-%.0f%s)" % (top, unit), "dim"))
                lines += self._graph_lines("temp", width, graph_rows, top=top, tag="ok")
        else:
            lines.append(("no temperature sensors found", "dim"))
        return lines[: max(1, height)]

    @staticmethod
    def _temp_label(label: str) -> str:
        label = label.replace("Package id ", "P").replace("Core ", "C")
        label = label.replace("Physical id ", "S")
        parts = label.split()
        if len(parts) > 1 and parts[0].startswith("CPU"):
            label = parts[0][3:] + "/" + " ".join(parts[1:])
        return label or "temp"

    def _alerts_content(self, width: int, height: int, alerts: List[Alert]) -> List[Line]:
        lines: List[Line] = []
        for alert in alerts[: max(0, height)]:
            tag = "crit" if alert.level == "CRIT" else "warn"
            lines.append(("%s %s" % (alert.level, alert.message), tag))
        if not alerts:
            lines.append(("All checks OK", "ok"))
        if self.snapshot and self.snapshot.slow is None:
            lines.append(("slow checks: collecting\u2026", "dim"))
        error = self.worker.error()
        if error:
            lines.append(("slow checks failed: %s" % error[: max(10, width - 20)], "crit"))
        return lines[: max(1, height)]

    def _updates_content(self, height: int) -> List[Line]:
        assert self.snapshot is not None
        slow = self.snapshot.slow
        if slow is None:
            return [("collecting\u2026", "dim")]
        updates = slow.updates
        if not updates.available:
            return [("dnf unavailable/disabled", "dim")]
        reboot = updates.reboot_required
        lines: List[Line] = [
            (
                "updates %s  security %s"
                % (
                    "?" if updates.updates is None else updates.updates,
                    "?" if updates.security is None else updates.security,
                ),
                "warn" if (updates.security or 0) > 0 else "",
            ),
            (
                "reboot %s" % ("unknown" if reboot is None else ("required" if reboot else "not required")),
                "warn" if reboot else "dim",
            ),
            (
                "restart services %s"
                % ("?" if updates.restart_services is None else updates.restart_services),
                "dim",
            ),
        ]
        return lines[: max(1, height)]

    def _journal_content(self, width: int, height: int) -> List[Line]:
        assert self.snapshot is not None
        slow = self.snapshot.slow
        if slow is None:
            return [("collecting\u2026", "dim")]
        journal = slow.journal
        if not journal.available:
            return [("journald unavailable", "dim")]
        if not journal.lines:
            return [("no matching entries", "dim")]
        lines = list(reversed(journal.lines))
        start = min(self.journal_offset, max(0, len(lines) - 1))
        out: List[Line] = []
        for line in lines[start:]:
            text = line if len(line) <= width else line[: max(0, width - 1)] + "\u2026"
            lowered = text.lower()
            tag = "warn" if any(word in lowered for word in ("fail", "error", "crit", "denied", "oom")) else ""
            out.append((text, tag))
            if len(out) >= height:
                break
        return out

    def _filtered_procs(self):
        assert self.snapshot is not None
        procs = self.snapshot.procs
        needle = self.proc_filter.lower()
        if needle:
            procs = [
                item
                for item in procs
                if needle in item.name.lower() or needle in item.user.lower() or needle in item.cmd.lower()
            ]
        if self.proc_sort == "mem":
            procs = sorted(procs, key=lambda item: (-item.mem, -item.rss))
        elif self.proc_sort == "time":
            procs = sorted(procs, key=lambda item: -item.cpu_time)
        elif self.proc_sort == "pid":
            procs = sorted(procs, key=lambda item: item.pid)
        else:
            procs = sorted(procs, key=lambda item: (-item.cpu, -item.rss))
        return procs

    def _process_content(self, width: int, height: int) -> List[Line]:
        procs = self._filtered_procs()
        total = len(procs)
        compact = self.maximized != "processes"
        if compact:
            procs = procs[: max(1, min(len(procs), self.cfg.process_rows))]
            self.selected = max(0, min(len(procs) - 1, self.selected))
            self.proc_offset = 0
        else:
            rows = max(1, height - 1)
            if procs:
                self.selected = max(0, min(len(procs) - 1, self.selected))
                if self.selected < self.proc_offset:
                    self.proc_offset = self.selected
                if self.selected >= self.proc_offset + rows:
                    self.proc_offset = self.selected - rows + 1
                self.proc_offset = max(0, min(self.proc_offset, max(0, len(procs) - rows)))
            else:
                self.proc_offset = 0

        if width >= 70:
            header = "%6s %-9s %5s %5s %6s %1s %7s  %s" % (
                "PID", "USER", "CPU%", "MEM%", "RSS", "S", "TIME", "COMMAND",
            )
        else:
            header = "%6s %5s %5s %6s  %s" % ("PID", "CPU%", "MEM%", "RSS", "COMMAND")
        lines: List[Line] = [(header[:width], "dim")]
        if compact:
            visible = procs[: max(0, height - 1)]
        else:
            visible = procs[self.proc_offset: self.proc_offset + max(1, height - 1)]
        offset = 0 if compact else self.proc_offset
        for index, proc in enumerate(visible):
            absolute = offset + index
            if width >= 70:
                text = "%6d %-9s %5.1f %5.1f %6s %1s %7s  %s" % (
                    proc.pid,
                    proc.user[:9],
                    proc.cpu,
                    proc.mem,
                    human_bytes(proc.rss),
                    proc.state,
                    _cpu_time(proc.cpu_time),
                    proc.cmd or proc.name,
                )
            else:
                text = "%6d %5.1f %5.1f %6s  %s" % (
                    proc.pid,
                    proc.cpu,
                    proc.mem,
                    human_bytes(proc.rss),
                    proc.cmd or proc.name,
                )
            tag = "sel" if absolute == self.selected else ""
            lines.append((text, tag))
        if compact and total > len(visible) and len(lines) < height:
            lines.append(("  +%d more  (e expands)" % (total - len(visible)), "dim"))
        if not procs:
            lines.append(("no processes match filter", "dim"))
        return lines


def run_dashboard(cfg: AppConfig, refresh: Optional[float] = None, color: bool = True) -> None:
    Dashboard(cfg, refresh=refresh, color=color).run()
