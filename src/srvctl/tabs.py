"""Content of the app's tabs, as (text, colour tag) lines plus selectable items. No curses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .collectors.blockdev import Eligibility
from .config import AppConfig
from .history import predict_full_days
from .model import Snapshot
from .renderers import errors_text, updates_text
from .util import human_bytes

Line = Tuple[str, str]

TABS = ("overview", "raid", "disks", "services", "gentoo", "errors")
TAB_TITLES = {
    "overview": "Overview",
    "raid": "RAID",
    "disks": "Disks",
    "services": "Services",
    "gentoo": "Gentoo",
    "errors": "Errors",
}
COLLECTING = ("collecting\u2026", "dim")
DISK_PREFIX = "disk:"  # RAID-tab items for disks outside any array, e.g. "disk:sdb"


def clamp_offset(offset: int, total: int, body_h: int) -> int:
    """Scroll offset that never scrolls past the point where the last line is visible."""
    return max(0, min(offset, total - body_h))


@dataclass
class TabView:
    lines: List[Line] = field(default_factory=list)
    items: List[str] = field(default_factory=list)
    item_rows: List[int] = field(default_factory=list)

    def add(self, text: str, tag: str = "", width: int = 0, item: Optional[str] = None) -> None:
        if width:
            text = text[:width]
        if item is not None:
            self.items.append(item)
            self.item_rows.append(len(self.lines))
        self.lines.append((text, tag))


class Selection:
    """The selected item, remembered by key so refreshes don't move it."""

    def __init__(self) -> None:
        self.key: Optional[str] = None
        self.index = 0

    def sync(self, view: TabView) -> None:
        if not view.items:
            self.key, self.index = None, 0
            return
        if self.key in view.items:
            self.index = view.items.index(self.key)
        else:
            self.index = max(0, min(len(view.items) - 1, self.index))
            self.key = view.items[self.index]

    def move(self, view: TabView, delta: int) -> None:
        self.sync(view)
        if view.items:
            self.index = max(0, min(len(view.items) - 1, self.index + delta))
            self.key = view.items[self.index]

    def row(self, view: TabView) -> Optional[int]:
        if self.key in view.items:
            return view.item_rows[view.items.index(self.key)]
        return None


def raid_view(snap: Snapshot, eligibility: List[Eligibility], width: int) -> TabView:
    view = TabView()
    if not snap.raid:
        view.add("No arrays yet \u2014 press c to create one", "accent", width)
    for array in snap.raid:
        if array.degraded or array.state == "inactive":
            tag = "crit"
        elif array.sync_action not in ("", "idle"):
            tag = "warn"
        else:
            tag = "ok"
        size = human_bytes(array.size) + "B" if array.size else ""
        sync = ""
        if array.progress is not None:
            sync = "  %s %.1f%% %s" % (array.sync_action, array.progress, array.eta)
        view.add(("%s  %s  %s%s  [%s]  %s%s" % (array.name, array.level or "?", array.state,
                                               " degraded" if array.degraded else "", array.bitmap or "-",
                                               size, sync)).rstrip(), tag, width, item=array.name)
        for role, devs, role_tag in (("member", array.members, "ok"), ("FAILED", array.failed, "crit"),
                                     ("spare", array.spares, "dim")):
            for dev in devs:
                view.add("    %-10s %s" % (dev, role), role_tag, width, item="%s:%s" % (array.name, dev))
    view.add("", "")
    view.add("Disks  (c create \u00b7 a add \u00b7 x remove \u00b7 R replace \u00b7 s scrub)", "accent", width)
    if not eligibility:
        view.add("  no disks found (lsblk)", "dim", width)
    for e in eligibility:
        status = "usable" if e.ok else "no: " + e.reason
        view.add("  %-8s %7.0f GB  %-20s %s" % (e.disk.name, e.disk.size / 1e9, (e.disk.model or "?")[:20],
                                                status), "ok" if e.ok else "dim", width, item=DISK_PREFIX + e.disk.name)
    return view


def disks_view(snap: Snapshot, samples: List[dict], cfg: AppConfig, width: int) -> TabView:
    th = cfg.thresholds
    view = TabView()
    view.add("SMART", "accent", width)
    if snap.slow is None:
        view.add(*COLLECTING)
    elif not snap.slow.smart:
        view.add("  no SMART data (is smartmontools installed?)", "dim", width)
    else:
        for rep in snap.slow.smart:
            if not rep.available:
                view.add("%-8s SMART %s" % (rep.device, rep.note or "n/a"), "dim", width)
                continue
            tag = "ok"
            if rep.passed is False:
                tag = "crit"
            elif rep.reallocated or rep.pending or rep.uncorrectable:
                tag = "warn"
            if rep.temp_c is not None:
                if rep.temp_c >= th.temp_crit:
                    tag = "crit"
                elif rep.temp_c >= th.temp_warn and tag == "ok":
                    tag = "warn"
            health = {True: "PASSED", False: "FAILED", None: "?"}[rep.passed]
            temp = "-" if rep.temp_c is None else "%d\u00b0C" % rep.temp_c
            dash = lambda v: "-" if v is None else v  # noqa: E731
            view.add("%-8s %-6s %6s  realloc %s  pending %s  uncorrectable %s  errors %d" % (
                rep.device, health, temp, dash(rep.reallocated), dash(rep.pending), dash(rep.uncorrectable),
                rep.error_log_count), tag, width)
    view.add("", "")
    view.add("Filesystems", "accent", width)
    if not snap.mounts:
        view.add("  no filesystems found", "dim", width)
    for mount in snap.mounts:
        tag = "crit" if mount.pct >= th.disk_crit or mount.ro else ("warn" if mount.pct >= th.disk_warn else "ok")
        days = predict_full_days(samples, mount.mount)
        full = "" if days is None else "  full in ~%.0f days" % days
        inode = "" if mount.inode_pct is None else "  inodes %.0f%%" % mount.inode_pct
        view.add("%-16s %3.0f%%  %s/%s%s%s%s" % (mount.mount, mount.pct, human_bytes(mount.used),
                                              human_bytes(mount.total), inode, "  READ-ONLY" if mount.ro else "",
                                              full), tag, width)
    return view


def services_view(snap: Snapshot, width: int) -> TabView:
    view = TabView()
    if snap.slow is None:
        view.add(*COLLECTING)
        return view
    services = snap.slow.services
    if not services.available:
        view.add(services.note or "OpenRC unavailable", "dim", width)
        return view
    bad = {e.name for e in services.bad}
    if services.bad:
        view.add("Problems  (r restart)", "crit", width)
        for e in services.bad:
            view.add("  %-24s %-10s %s" % (e.name, e.state, e.runlevel), "crit", width, item=e.name)
        view.add("", "")
    else:
        view.add("All runlevel services OK  (r restart the selected one)", "ok", width)
    runlevel = None
    seen = set(bad)
    for e in services.entries:
        if e.name in seen:
            continue
        seen.add(e.name)
        if e.runlevel != runlevel:
            runlevel = e.runlevel
            view.add("%s" % (runlevel or "other"), "accent", width)
        view.add("  %-24s %s" % (e.name, e.state), "ok" if e.state == "started" else "dim", width, item=e.name)
    return view


def _text_view(text: str, width: int, warn_if) -> TabView:
    view = TabView()
    for line in text.splitlines():
        view.add(line, "warn" if warn_if(line) else "", width)
    return view


def gentoo_view(snap: Snapshot, width: int) -> TabView:
    if snap.slow is None:
        return TabView(lines=[COLLECTING])

    def warn(line: str) -> bool:
        value = line.partition(": ")[2]
        if line.startswith("Kernel:"):
            return not value.startswith("running kernel matches")
        return line.startswith(("Pending", "GLSA", "Config")) and value not in ("0", "none", "n/a", "?")

    return _text_view(updates_text(snap), width, warn)


def errors_view(snap: Snapshot, width: int) -> TabView:
    return _text_view(errors_text(snap), width, lambda line: bool(line) and not line.startswith((" ", "No ")))
