"""Configuration loading for srvctl.

Config is INI-style to stay compatible with RHEL 9's Python 3.9 without
third-party packages.  Locations, highest precedence first:

1. ``--config`` path
2. ``$SRVMON_CONFIG``
3. ``~/.config/srvctl/config.ini``
4. ``/etc/srvctl.conf``

Missing files simply use built-in defaults.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from typing import List, Optional

DEFAULT_CONFIG_TEXT = """\
[general]
# Seconds between fast UI refreshes (CPU, memory, disks, network, processes).
refresh = 2
# Seconds between slow refreshes (services, journal, updates, security).
slow_refresh = 30

[thresholds]
# Percentages at which checks report WARN / CRIT.
disk_warn = 85
disk_crit = 95
inode_warn = 85
inode_crit = 95
mem_warn = 85
mem_crit = 95
swap_warn = 90
swap_crit = 98
cpu_warn = 95
cpu_crit = 99
# Load average per CPU core.
load_warn_per_core = 1.0
load_crit_per_core = 2.0
# Linux pressure stall information, "some" average over 60s, percent.
psi_cpu_warn = 50
psi_cpu_crit = 80
psi_mem_warn = 20
psi_mem_crit = 40
psi_io_warn = 25
psi_io_crit = 50
# Failed SSH logins inside the journal window before warning.
ssh_fail_warn = 10
# Warn if a watched service is stopped (failed is always CRIT).
watched_service_warn = true
# Warn if SELinux is permissive or disabled, and if firewalld is stopped.
check_selinux = true
check_firewall = true
# Report pending package updates as a warning.
updates_warn = true

[services]
# Comma separated systemd units to watch on the dashboard.
watch = sshd, chronyd, firewalld

[processes]
# Rows in the compact top-processes panel. Press 'e' in the dashboard to
# expand the panel into the full scrollable process table.
rows = 4

[logs]
# journalctl window passed as --since and minimum priority (-p).
window = 1h
priority = err
max_lines = 100

[updates]
# auto = use dnf when present, off = disable package checks.
enabled = auto
"""


def _to_float(value: str, fallback: float) -> float:
    try:
        return float(value.strip())
    except (AttributeError, TypeError, ValueError):
        return fallback


def _to_int(value: str, fallback: int) -> int:
    try:
        return int(value.strip())
    except (AttributeError, TypeError, ValueError):
        return fallback


def _to_bool(value: str, fallback: bool) -> bool:
    if value is None:
        return fallback
    text = value.strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return fallback


@dataclass
class Thresholds:
    disk_warn: float = 85.0
    disk_crit: float = 95.0
    inode_warn: float = 85.0
    inode_crit: float = 95.0
    mem_warn: float = 85.0
    mem_crit: float = 95.0
    swap_warn: float = 90.0
    swap_crit: float = 98.0
    cpu_warn: float = 95.0
    cpu_crit: float = 99.0
    load_warn_per_core: float = 1.0
    load_crit_per_core: float = 2.0
    psi_cpu_warn: float = 50.0
    psi_cpu_crit: float = 80.0
    psi_mem_warn: float = 20.0
    psi_mem_crit: float = 40.0
    psi_io_warn: float = 25.0
    psi_io_crit: float = 50.0
    ssh_fail_warn: float = 10.0
    watched_service_warn: bool = True
    check_selinux: bool = True
    check_firewall: bool = True
    updates_warn: bool = True
    temp_warn: float = 50.0
    temp_crit: float = 60.0
    sync_warn_days: float = 7.0
    sync_crit_days: float = 30.0


@dataclass
class AppConfig:
    refresh: float = 2.0
    slow_refresh: float = 30.0
    thresholds: Thresholds = field(default_factory=Thresholds)
    watch: List[str] = field(default_factory=lambda: ["sshd", "chronyd", "firewalld"])
    process_rows: int = 4
    log_window: str = "1h"
    log_priority: str = "err"
    log_max_lines: int = 100
    updates_enabled: str = "auto"
    path: Optional[str] = None


def default_paths() -> List[str]:
    paths = []
    env_path = os.environ.get("SRVMON_CONFIG")
    if env_path:
        paths.append(env_path)
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    paths.append(os.path.join(xdg, "srvctl", "config.ini"))
    paths.append("/etc/srvctl.conf")
    return paths


def load_config(path: Optional[str] = None) -> AppConfig:
    config = AppConfig()
    selected = None
    if path:
        selected = path
    else:
        for candidate in default_paths():
            if os.path.isfile(candidate):
                selected = candidate
                break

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
        th.disk_warn = _to_float(sec.get("disk_warn"), th.disk_warn)
        th.disk_crit = _to_float(sec.get("disk_crit"), th.disk_crit)
        th.inode_warn = _to_float(sec.get("inode_warn"), th.inode_warn)
        th.inode_crit = _to_float(sec.get("inode_crit"), th.inode_crit)
        th.mem_warn = _to_float(sec.get("mem_warn"), th.mem_warn)
        th.mem_crit = _to_float(sec.get("mem_crit"), th.mem_crit)
        th.swap_warn = _to_float(sec.get("swap_warn"), th.swap_warn)
        th.swap_crit = _to_float(sec.get("swap_crit"), th.swap_crit)
        th.cpu_warn = _to_float(sec.get("cpu_warn"), th.cpu_warn)
        th.cpu_crit = _to_float(sec.get("cpu_crit"), th.cpu_crit)
        th.load_warn_per_core = _to_float(
            sec.get("load_warn_per_core"), th.load_warn_per_core
        )
        th.load_crit_per_core = _to_float(
            sec.get("load_crit_per_core"), th.load_crit_per_core
        )
        th.psi_io_warn = _to_float(sec.get("psi_io_warn"), th.psi_io_warn)
        th.psi_io_crit = _to_float(sec.get("psi_io_crit"), th.psi_io_crit)
        th.psi_cpu_warn = _to_float(sec.get("psi_cpu_warn"), th.psi_cpu_warn)
        th.psi_cpu_crit = _to_float(sec.get("psi_cpu_crit"), th.psi_cpu_crit)
        th.psi_mem_warn = _to_float(sec.get("psi_mem_warn"), th.psi_mem_warn)
        th.psi_mem_crit = _to_float(sec.get("psi_mem_crit"), th.psi_mem_crit)
        th.ssh_fail_warn = _to_float(sec.get("ssh_fail_warn"), th.ssh_fail_warn)
        th.watched_service_warn = _to_bool(
            sec.get("watched_service_warn"), th.watched_service_warn
        )
        th.check_selinux = _to_bool(sec.get("check_selinux"), th.check_selinux)
        th.check_firewall = _to_bool(sec.get("check_firewall"), th.check_firewall)
        th.updates_warn = _to_bool(sec.get("updates_warn"), th.updates_warn)

    if parser.has_section("services"):
        raw = parser["services"].get("watch", "")
        watch = [item.strip() for item in raw.replace("\n", ",").split(",") if item.strip()]
        if watch:
            config.watch = watch

    if parser.has_section("processes"):
        config.process_rows = _to_int(
            parser["processes"].get("rows"), config.process_rows
        )

    if parser.has_section("logs"):
        sec = parser["logs"]
        config.log_window = sec.get("window", config.log_window).strip() or config.log_window
        config.log_priority = sec.get("priority", config.log_priority).strip() or config.log_priority
        config.log_max_lines = _to_int(sec.get("max_lines"), config.log_max_lines)

    if parser.has_section("updates"):
        value = parser["updates"].get("enabled", config.updates_enabled).strip().lower()
        if value in ("auto", "on", "off", "true", "false", "yes", "no"):
            config.updates_enabled = value

    # Basic sanity bounds so a bad config cannot freeze the UI.
    config.refresh = max(0.5, min(60.0, config.refresh))
    config.slow_refresh = max(5.0, min(3600.0, config.slow_refresh))
    config.log_max_lines = max(1, min(2000, config.log_max_lines))
    config.process_rows = max(1, min(50, config.process_rows))
    return config


def write_default_config(path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(DEFAULT_CONFIG_TEXT)
