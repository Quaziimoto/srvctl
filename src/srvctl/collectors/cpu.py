"""CPU utilisation sampler built on /proc/stat and /proc/pressure/cpu."""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

from ..model import CpuInfo
from ..util import clamp, safe_read
from .system import read_psi

CpuTimes = Tuple[int, int]  # (busy, total) in USER_HZ ticks


def parse_cpu_stat(text: str) -> Dict[str, CpuTimes]:
    """Parse /proc/stat CPU lines into ``{name: (busy, total)}``."""
    parsed: Dict[str, CpuTimes] = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        name = parts[0]
        try:
            values = [int(item) for item in parts[1:9]]
        except ValueError:
            continue
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)
        parsed[name] = (max(0, total - idle), total)
    return parsed


def _delta_pct(previous: Optional[CpuTimes], current: CpuTimes) -> float:
    if previous is None:
        return 0.0
    busy = current[0] - previous[0]
    total = current[1] - previous[1]
    if total <= 0:
        return 0.0
    return clamp(busy / total * 100.0, 0.0, 100.0)


def _cpu_freq_mhz() -> Optional[float]:
    text = safe_read("/proc/cpuinfo")
    freqs = []
    for line in text.splitlines():
        if line.lower().startswith("cpu mhz"):
            try:
                freqs.append(float(line.split(":", 1)[1].strip()))
            except (IndexError, ValueError):
                pass
    if freqs:
        return sum(freqs) / len(freqs)
    # ARM / containers may expose scaling instead.
    text = safe_read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    try:
        return float(text.strip()) / 1000.0
    except ValueError:
        return None


def _procs_from_stat() -> Tuple[int, int]:
    running = 0
    for line in safe_read("/proc/stat").splitlines():
        if line.startswith("procs_running"):
            try:
                running = int(line.split()[1])
            except (IndexError, ValueError):
                pass
            break
    return running, 0


class CpuSampler:
    def __init__(self) -> None:
        self._previous: Dict[str, CpuTimes] = {}
        self._freq = _cpu_freq_mhz()

    def sample(self) -> CpuInfo:
        parsed = parse_cpu_stat(safe_read("/proc/stat"))
        total_pct = _delta_pct(self._previous.get("cpu"), parsed.get("cpu"))
        cores: List[float] = []
        for name in sorted(parsed):
            if name == "cpu":
                continue
            cores.append(_delta_pct(self._previous.get(name), parsed[name]))
        self._previous = parsed

        # /proc/stat does not expose a process total directly; count /proc entries.
        procs_total = 0
        try:
            procs_total = sum(1 for entry in os.listdir("/proc") if entry.isdigit())
        except OSError:
            pass
        running, _ = _procs_from_stat()

        return CpuInfo(
            total=total_pct,
            per_core=cores,
            freq_mhz=self._freq,
            psi=read_psi("/proc/pressure/cpu"),
            procs_running=running,
            procs_total=procs_total,
        )
