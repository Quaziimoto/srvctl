"""Filesystem usage, inode usage, read-only mounts and block device I/O."""

from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from ..model import DiskIO, MountUsage
from ..util import safe_read

SKIP_FSTYPES = {
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "sysfs",
    "tmpfs",
    "tracefs",
}

SECTOR = 512


def _unescape_mount(value: str) -> str:
    return value.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")


def parse_mounts(text: str) -> List[Tuple[str, str, str, str]]:
    """Parse /proc/mounts into (device, mountpoint, fstype, options)."""
    mounts = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        mounts.append(
            (
                _unescape_mount(parts[0]),
                _unescape_mount(parts[1]),
                parts[2],
                parts[3],
            )
        )
    return mounts


def parse_diskstats(text: str) -> Dict[str, Dict[str, int]]:
    """Parse /proc/diskstats into per-device counters."""
    stats: Dict[str, Dict[str, int]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 14:
            continue
        try:
            stats[parts[2]] = {
                "reads": int(parts[3]),
                "sectors_read": int(parts[5]),
                "writes": int(parts[7]),
                "sectors_written": int(parts[9]),
                "io_ms": int(parts[12]),
            }
        except (IndexError, ValueError):
            continue
    return stats


def _block_devices() -> List[str]:
    try:
        names = os.listdir("/sys/block")
    except OSError:
        return []
    devices = []
    for name in names:
        if name.startswith(("loop", "ram", "zram", "sr", "fd")):
            continue
        devices.append(name)
    return sorted(devices)


class DiskSampler:
    def __init__(self) -> None:
        self._previous: Dict[str, Dict[str, int]] = {}
        self._previous_at: Optional[float] = None

    def _mounts(self) -> List[MountUsage]:
        usage: List[MountUsage] = []
        seen = set()
        for device, mount, fstype, options in parse_mounts(safe_read("/proc/mounts")):
            if fstype in SKIP_FSTYPES:
                continue
            if mount in seen:
                continue
            try:
                st = os.statvfs(mount)
            except OSError:
                continue
            total = st.f_blocks * st.f_frsize
            if total <= 0:
                continue
            free = st.f_bavail * st.f_frsize
            used = total - st.f_bfree * st.f_frsize
            pct = used / (used + free) * 100.0 if (used + free) > 0 else 0.0
            inode_pct: Optional[float] = None
            if st.f_files > 0:
                used_inodes = st.f_files - st.f_ffree
                avail_inodes = st.f_favail
                denom = used_inodes + avail_inodes
                inode_pct = used_inodes / denom * 100.0 if denom > 0 else 0.0
            seen.add(mount)
            usage.append(
                MountUsage(
                    mount=mount,
                    fstype=fstype,
                    total=total,
                    used=used,
                    free=free,
                    pct=pct,
                    inode_pct=inode_pct,
                    ro="ro" in options.split(","),
                )
            )
        usage.sort(key=lambda item: (-item.pct, item.mount))
        return usage

    def _io(self) -> List[DiskIO]:
        now = time.monotonic()
        stats = parse_diskstats(safe_read("/proc/diskstats"))
        result: List[DiskIO] = []
        elapsed = (now - self._previous_at) if self._previous_at else 0.0
        for device in _block_devices():
            current = stats.get(device)
            if not current:
                continue
            previous = self._previous.get(device)
            read_bps = write_bps = read_iops = write_iops = util = 0.0
            if previous and elapsed > 0:
                read_bps = max(0, current["sectors_read"] - previous["sectors_read"]) * SECTOR / elapsed
                write_bps = max(0, current["sectors_written"] - previous["sectors_written"]) * SECTOR / elapsed
                read_iops = max(0, current["reads"] - previous["reads"]) / elapsed
                write_iops = max(0, current["writes"] - previous["writes"]) / elapsed
                util = max(0.0, min(100.0, (current["io_ms"] - previous["io_ms"]) / (elapsed * 1000.0) * 100.0))
            result.append(
                DiskIO(
                    device=device,
                    read_bps=read_bps,
                    write_bps=write_bps,
                    read_iops=read_iops,
                    write_iops=write_iops,
                    util=util,
                )
            )
        result.sort(key=lambda item: -(item.read_bps + item.write_bps))
        self._previous = stats
        self._previous_at = now
        return result

    def sample(self) -> Tuple[List[MountUsage], List[DiskIO]]:
        return self._mounts(), self._io()
