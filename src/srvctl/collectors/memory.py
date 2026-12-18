"""Memory and swap metrics from /proc/meminfo, /proc/vmstat and PSI."""

from __future__ import annotations

import time
from typing import Dict, Optional

from ..model import MemInfo
from ..util import safe_read
from .system import read_psi


def parse_meminfo(text: str) -> Dict[str, int]:
    """Parse /proc/meminfo into bytes."""
    values: Dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        parts = raw.split()
        if not parts:
            continue
        try:
            number = int(parts[0])
        except ValueError:
            continue
        if len(parts) > 1 and parts[1].lower() == "kb":
            number *= 1024
        values[key] = number
    return values


def parse_vmstat(text: str) -> Dict[str, int]:
    values: Dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                values[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return values


def _page_size() -> int:
    try:
        return int(__import__("os").sysconf("SC_PAGE_SIZE"))
    except (ValueError, OSError):
        return 4096


class MemSampler:
    def __init__(self) -> None:
        self._prev_swap_in: Optional[int] = None
        self._prev_swap_out: Optional[int] = None
        self._prev_at: Optional[float] = None
        self._page = _page_size()

    def sample(self) -> MemInfo:
        info = parse_meminfo(safe_read("/proc/meminfo"))
        vm = parse_vmstat(safe_read("/proc/vmstat"))
        now = time.monotonic()

        total = info.get("MemTotal", 0)
        available = info.get("MemAvailable", info.get("MemFree", 0))
        used = max(0, total - available)
        swap_total = info.get("SwapTotal", 0)
        swap_free = info.get("SwapFree", 0)
        swap_used = max(0, swap_total - swap_free)

        swap_in_rate = 0.0
        swap_out_rate = 0.0
        pswpin = vm.get("pswpin")
        pswpout = vm.get("pswpout")
        if (
            self._prev_at is not None
            and self._prev_swap_in is not None
            and self._prev_swap_out is not None
            and pswpin is not None
            and pswpout is not None
            and now > self._prev_at
        ):
            elapsed = now - self._prev_at
            swap_in_rate = max(0.0, (pswpin - self._prev_swap_in) * self._page / elapsed)
            swap_out_rate = max(0.0, (pswpout - self._prev_swap_out) * self._page / elapsed)
        if pswpin is not None:
            self._prev_swap_in = pswpin
        if pswpout is not None:
            self._prev_swap_out = pswpout
        self._prev_at = now

        return MemInfo(
            total=total,
            used=used,
            available=available,
            buffers=info.get("Buffers", 0),
            cached=info.get("Cached", 0),
            dirty=info.get("Dirty", 0),
            swap_total=swap_total,
            swap_used=swap_used,
            swap_in=swap_in_rate,
            swap_out=swap_out_rate,
            psi=read_psi("/proc/pressure/memory"),
            psi_io=read_psi("/proc/pressure/io"),
        )
