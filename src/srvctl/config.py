"""Configuration loading for srvctl.

INI-style, standard library only.  Locations, highest precedence first:

1. ``--config`` path
2. ``$SRVCTL_CONFIG``
3. ``~/.config/srvctl/config.ini``
4. ``/etc/srvctl.conf``

Missing files simply use built-in defaults.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field, fields
from typing import List, Optional

DEFAULT_CONFIG_TEXT = """\
[general]
# Seconds between fast dashboard refreshes (CPU, memory, disks, network).
refresh = 2
# Seconds between slow refreshes (OpenRC, kernel log, portage, SMART).
slow_refresh = 30

[thresholds]
# Filesystem and inode usage, percent: WARN / CRIT.
disk_warn = 80
disk_crit = 90
inode_warn = 80
inode_crit = 90
# Days until a filesystem is predicted to be full (from usage history).
full_warn_days = 30
full_crit_days = 7
# Disk temperature, degrees C.
temp_warn = 50
temp_crit = 60
# Days since the last emerge --sync.
sync_warn_days = 7
sync_crit_days = 30
# Memory and swap, percent.
mem_warn = 85
mem_crit = 95
swap_warn = 90
swap_crit = 98
cpu_warn = 95
cpu_crit = 99
# Load average per CPU core.
load_warn_per_core = 2.0
load_crit_per_core = 4.0
# Linux pressure stall information, "some" average over 60s, percent.
psi_cpu_warn = 50
psi_cpu_crit = 80
psi_mem_warn = 20
psi_mem_crit = 40
psi_io_warn = 25
psi_io_crit = 50
# Kernel log window for disk / I/O errors, hours.
klog_hours = 24

[processes]
# Rows in the compact top-processes panel ('e' expands it in the dashboard).
rows = 4
"""


def _to_float(value: Optional[str], fallback: float) -> float:
    try:
        return float(value) if value is not None else fallback
    except ValueError:
        return fallback


def _to_int(value: Optional[str], fallback: int) -> int:
    try:
        return int(value) if value is not None else fallback
    except ValueError:
        return fallback


@dataclass
class Thresholds:
    disk_warn: float = 80.0
    disk_crit: float = 90.0
    inode_warn: float = 80.0
    inode_crit: float = 90.0
    full_warn_days: float = 30.0
    full_crit_days: float = 7.0
    temp_warn: float = 50.0
    temp_crit: float = 60.0
    sync_warn_days: float = 7.0
    sync_crit_days: float = 30.0
    mem_warn: float = 85.0
    mem_crit: float = 95.0
    swap_warn: float = 90.0
    swap_crit: float = 98.0
    cpu_warn: float = 95.0
    cpu_crit: float = 99.0
    load_warn_per_core: float = 2.0
    load_crit_per_core: float = 4.0
    psi_cpu_warn: float = 50.0
    psi_cpu_crit: float = 80.0
    psi_mem_warn: float = 20.0
    psi_mem_crit: float = 40.0
    psi_io_warn: float = 25.0
    psi_io_crit: float = 50.0
    klog_hours: float = 24.0


@dataclass
class AppConfig:
    refresh: float = 2.0
    slow_refresh: float = 30.0
    thresholds: Thresholds = field(default_factory=Thresholds)
    process_rows: int = 4
    path: Optional[str] = None


def default_paths() -> List[str]:
    paths = []
    env_path = os.environ.get("SRVCTL_CONFIG")
    if env_path:
        paths.append(env_path)
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    paths.append(os.path.join(xdg, "srvctl", "config.ini"))
    paths.append("/etc/srvctl.conf")
    return paths


def load_config(path: Optional[str] = None) -> AppConfig:
    config = AppConfig()
    selected = path
    if not selected:
        selected = next((p for p in default_paths() if os.path.isfile(p)), None)
    if not selected:
        return config

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(selected, encoding="utf-8")
    except (configparser.Error, OSError):
        # A broken config should never stop monitoring; fall back to defaults.
        return config

    config.path = selected
    if parser.has_section("general"):
        general = parser["general"]
        config.refresh = _to_float(general.get("refresh"), config.refresh)
        config.slow_refresh = _to_float(general.get("slow_refresh"), config.slow_refresh)

    if parser.has_section("thresholds"):
        sec = parser["thresholds"]
        th = config.thresholds
        for item in fields(Thresholds):
            setattr(th, item.name, _to_float(sec.get(item.name), getattr(th, item.name)))

    if parser.has_section("processes"):
        config.process_rows = _to_int(parser["processes"].get("rows"), config.process_rows)

    # Basic sanity bounds so a bad config cannot freeze the UI.
    config.refresh = max(0.5, min(60.0, config.refresh))
    config.slow_refresh = max(5.0, min(3600.0, config.slow_refresh))
    config.process_rows = max(1, min(50, config.process_rows))
    return config


def write_default_config(path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(DEFAULT_CONFIG_TEXT)
