"""Kernel checks: md RAID support in the kernel config, running vs installed sources."""

from __future__ import annotations

import gzip
import os
from typing import Dict, List, Optional

BASE = ["CONFIG_MD", "CONFIG_BLK_DEV_MD"]
REQUIRED = {
    "raid0": ["CONFIG_MD_RAID0"],
    "raid1": ["CONFIG_MD_RAID1"],
    "raid5": ["CONFIG_MD_RAID456"],
    "raid6": ["CONFIG_MD_RAID456"],
    "raid10": ["CONFIG_MD_RAID10"],
}


def parse_kconfig(text: str) -> Dict[str, str]:
    out = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("CONFIG_") and "=" in line:
            key, _, value = line.partition("=")
            if value in ("y", "m"):
                out[key] = value
    return out


def missing_options(level: str, kconfig: Dict[str, str]) -> List[str]:
    return [opt for opt in BASE + REQUIRED.get(level, []) if opt not in kconfig]


def load_kconfig() -> Optional[Dict[str, str]]:
    try:
        with gzip.open("/proc/config.gz", "rt") as fh:
            return parse_kconfig(fh.read())
    except OSError:
        pass
    for path in ("/boot/config-" + os.uname().release, "/usr/src/linux/.config"):
        try:
            with open(path) as fh:
                return parse_kconfig(fh.read())
        except OSError:
            continue
    return None


def kernel_mismatch(running: Optional[str] = None, src_target: Optional[str] = None) -> Optional[str]:
    if running is None:
        running = os.uname().release
    if src_target is None:
        try:
            src_target = os.path.realpath("/usr/src/linux") if os.path.islink("/usr/src/linux") else ""
        except OSError:
            src_target = ""
    base = os.path.basename(src_target or "")
    if not base.startswith("linux-"):
        return None
    installed = base[len("linux-"):]
    if installed == running:
        return None
    return "running kernel %s, but /usr/src/linux points to %s (reboot or rebuild?)" % (running, installed)
