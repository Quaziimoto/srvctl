"""Threshold evaluation shared by ``check`` and the dashboard alert panel."""

from __future__ import annotations

from typing import List, Optional

from .config import AppConfig, Thresholds
from .model import Alert, Snapshot


def level_for(value: float, warn: float, crit: float) -> Optional[str]:
    if value >= crit:
        return "CRIT"
    if value >= warn:
        return "WARN"
    return None


def overall(alerts: List[Alert]) -> str:
    if any(alert.level == "CRIT" for alert in alerts):
        return "CRIT"
    if alerts:
        return "WARN"
    return "OK"


def _check_disk(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    for mount in snapshot.mounts:
        level = level_for(mount.pct, th.disk_warn, th.disk_crit)
        if level:
            alerts.append(
                Alert(
                    level,
                    "disk",
                    "%s usage %.0f%% (warn %.0f%% / crit %.0f%%)"
                    % (mount.mount, mount.pct, th.disk_warn, th.disk_crit),
                )
            )
        if mount.inode_pct is not None:
            inode_level = level_for(mount.inode_pct, th.inode_warn, th.inode_crit)
            if inode_level:
                alerts.append(
                    Alert(
                        inode_level,
                        "inode",
                        "%s inode usage %.0f%% (warn %.0f%% / crit %.0f%%)"
                        % (mount.mount, mount.inode_pct, th.inode_warn, th.inode_crit),
                    )
                )
        if mount.ro and mount.mount not in ("/", "/boot", "/boot/efi"):
            alerts.append(Alert("WARN", "mount", "%s is mounted read-only" % mount.mount))
    return alerts


def _check_memory(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    mem = snapshot.mem
    if mem.total > 0:
        used_pct = mem.used / mem.total * 100.0
        level = level_for(used_pct, th.mem_warn, th.mem_crit)
        if level:
            alerts.append(
                Alert(
                    level,
                    "memory",
                    "RAM usage %.0f%% (warn %.0f%% / crit %.0f%%)"
                    % (used_pct, th.mem_warn, th.mem_crit),
                )
            )
    if mem.swap_total > 0:
        swap_pct = mem.swap_used / mem.swap_total * 100.0
        level = level_for(swap_pct, th.swap_warn, th.swap_crit)
        if level:
            alerts.append(
                Alert(
                    level,
                    "swap",
                    "swap usage %.0f%% (warn %.0f%% / crit %.0f%%)"
                    % (swap_pct, th.swap_warn, th.swap_crit),
                )
            )
    if mem.psi is not None:
        level = level_for(mem.psi, th.psi_mem_warn, th.psi_mem_crit)
        if level:
            alerts.append(Alert(level, "psi", "memory pressure some/60s %.1f%%" % mem.psi))
    if mem.psi_io is not None:
        level = level_for(mem.psi_io, th.psi_io_warn, th.psi_io_crit)
        if level:
            alerts.append(Alert(level, "psi", "I/O pressure some/60s %.1f%%" % mem.psi_io))
    return alerts


def _check_cpu(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    cpu = snapshot.cpu
    level = level_for(cpu.total, th.cpu_warn, th.cpu_crit)
    if level:
        alerts.append(
            Alert(
                level,
                "cpu",
                "CPU usage %.0f%% (warn %.0f%% / crit %.0f%%)"
                % (cpu.total, th.cpu_warn, th.cpu_crit),
            )
        )
    cores = max(1, snapshot.system.cpu_count)
    load_warn = th.load_warn_per_core * cores
    load_crit = th.load_crit_per_core * cores
    level = level_for(snapshot.system.load1, load_warn, load_crit)
    if level:
        alerts.append(
            Alert(
                level,
                "load",
                "load1 %.2f over %d cores (warn %.2f / crit %.2f)"
                % (snapshot.system.load1, cores, load_warn, load_crit),
            )
        )
    if cpu.psi is not None:
        level = level_for(cpu.psi, th.psi_cpu_warn, th.psi_cpu_crit)
        if level:
            alerts.append(Alert(level, "psi", "CPU pressure some/60s %.1f%%" % cpu.psi))
    return alerts


def _check_services(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    slow = snapshot.slow
    if slow is None or not slow.services.available:
        return alerts
    failed = slow.services.failed
    if failed:
        alerts.append(
            Alert("CRIT", "services", "%d failed unit(s): %s" % (len(failed), ", ".join(failed[:4])))
        )
    for entry in slow.services.watched:
        if entry.load_state in ("not-found", "masked", "unknown"):
            continue
        if entry.active == "failed":
            alerts.append(Alert("CRIT", "service", "%s is failed" % entry.name))
        elif entry.active != "active" and th.watched_service_warn:
            state = entry.active or "unknown"
            alerts.append(Alert("WARN", "service", "%s is %s" % (entry.name, state)))
    return alerts


def _check_updates(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    slow = snapshot.slow
    if slow is None or not slow.updates.available:
        return alerts
    updates = slow.updates
    if th.updates_warn:
        if updates.security:
            alerts.append(Alert("WARN", "updates", "%d security update(s) available" % updates.security))
        if updates.updates:
            alerts.append(Alert("WARN", "updates", "%d package update(s) available" % updates.updates))
        if updates.reboot_required:
            alerts.append(Alert("WARN", "updates", "reboot required to finish updates"))
    return alerts


def _check_security(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    slow = snapshot.slow
    if slow is None:
        return alerts
    security = slow.security
    failed_ssh = security.failed_ssh
    if failed_ssh is None:
        failed_ssh = slow.journal.failed_ssh
    if th.check_selinux and security.selinux not in ("Enforcing", "unavailable", "unknown"):
        alerts.append(Alert("WARN", "selinux", "SELinux is %s" % security.selinux.lower()))
    if th.check_firewall and security.firewall in ("not running", "inactive", "stopped"):
        alerts.append(Alert("WARN", "firewall", "host firewall is %s" % security.firewall))
    if failed_ssh is not None and failed_ssh >= th.ssh_fail_warn:
        alerts.append(
            Alert(
                "WARN",
                "access",
                "%d failed SSH login(s) in the last %s"
                % (failed_ssh, slow.journal.window),
            )
        )
    if slow.journal.oom:
        alerts.append(Alert("WARN", "oom", "%d OOM event(s) in the last 24h" % slow.journal.oom))
    return alerts


def evaluate(snapshot: Snapshot, cfg: AppConfig) -> List[Alert]:
    th = cfg.thresholds
    alerts: List[Alert] = []
    alerts.extend(_check_cpu(snapshot, th))
    alerts.extend(_check_memory(snapshot, th))
    alerts.extend(_check_disk(snapshot, th))
    alerts.extend(_check_services(snapshot, th))
    alerts.extend(_check_security(snapshot, th))
    alerts.extend(_check_updates(snapshot, th))
    return alerts
