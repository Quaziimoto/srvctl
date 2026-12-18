"""Process table sampler built from /proc (no psutil dependency)."""

from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from ..model import ProcInfo
from ..util import safe_read


def parse_proc_stat(text: str) -> Optional[Tuple[int, str, str, int, int, int, int]]:
    """Parse one /proc/<pid>/stat line.

    Returns ``(pid, comm, state, utime, stime, threads, starttime)`` or None.
    The command name is wrapped in parentheses and may itself contain spaces
    or parentheses, so split on the first ``(`` and last ``)``.
    """
    start = text.find("(")
    end = text.rfind(")")
    if start <= 0 or end <= start:
        return None
    try:
        pid = int(text[:start].strip())
    except ValueError:
        return None
    comm = text[start + 1:end]
    rest = text[end + 1:].split()
    if len(rest) < 20:
        return None
    try:
        state = rest[0]
        utime = int(rest[11])
        stime = int(rest[12])
        threads = int(rest[17])
        starttime = int(rest[19])
    except (IndexError, ValueError):
        return None
    return pid, comm, state, utime, stime, threads, starttime


def parse_statm(text: str) -> int:
    """Return resident pages from /proc/<pid>/statm."""
    parts = text.split()
    if len(parts) < 2:
        return 0
    try:
        return int(parts[1])
    except ValueError:
        return 0


def _page_size() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE"))
    except (ValueError, OSError):
        return 4096


def _clock_ticks() -> int:
    try:
        return int(os.sysconf("SC_CLK_TCK"))
    except (ValueError, OSError):
        return 100


_UNAME_CACHE: Dict[int, str] = {}


def _user_for_uid(uid: int) -> str:
    if uid in _UNAME_CACHE:
        return _UNAME_CACHE[uid]
    try:
        import pwd

        name = pwd.getpwuid(uid).pw_name
    except (KeyError, ImportError):
        name = str(uid)
    _UNAME_CACHE[uid] = name
    return name


def _read_cmdline(pid: int) -> str:
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            raw = handle.read(4096)
    except OSError:
        return ""
    if not raw:
        return ""
    text = raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    return text


class ProcSampler:
    def __init__(self) -> None:
        self._previous_cpu: Dict[int, int] = {}
        self._previous_at: Optional[float] = None
        self._page = _page_size()
        self._ticks = _clock_ticks()

    def sample(self, mem_total: int) -> Tuple[List[ProcInfo], Dict[str, int]]:
        now = time.monotonic()
        elapsed = (now - self._previous_at) if self._previous_at else 0.0
        current_cpu: Dict[int, int] = {}
        procs: List[ProcInfo] = []
        counts: Dict[str, int] = {}

        try:
            entries = os.listdir("/proc")
        except OSError:
            entries = []

        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            base = "/proc/%s" % entry
            stat = safe_read(base + "/stat")
            parsed = parse_proc_stat(stat)
            if not parsed:
                continue
            pid, comm, state, utime, stime, threads, _ = parsed
            cpu_ticks = utime + stime
            current_cpu[pid] = cpu_ticks
            counts[state] = counts.get(state, 0) + 1

            rss_pages = parse_statm(safe_read(base + "/statm"))
            rss = rss_pages * self._page
            previous = self._previous_cpu.get(pid)
            cpu = 0.0
            if previous is not None and elapsed > 0 and cpu_ticks >= previous:
                cpu = (cpu_ticks - previous) / self._ticks / elapsed * 100.0
                cpu = min(cpu, 999.0)
            try:
                uid = os.stat(base).st_uid
            except OSError:
                uid = -1
            mem = (rss / mem_total * 100.0) if mem_total > 0 else 0.0
            procs.append(
                ProcInfo(
                    pid=pid,
                    name=comm,
                    user=_user_for_uid(uid),
                    state=state,
                    cpu=cpu,
                    mem=mem,
                    rss=rss,
                    threads=threads,
                    cpu_time=cpu_ticks / self._ticks,
                    cmd=_read_cmdline(pid) or comm,
                )
            )

        self._previous_cpu = current_cpu
        self._previous_at = now
        return procs, counts
