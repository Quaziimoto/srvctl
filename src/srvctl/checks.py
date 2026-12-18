"""Threshold evaluation shared by ``check`` and the dashboard alert panel."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from .config import AppConfig, Thresholds
from .history import predict_full_days, smart_growing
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
    if any(alert.level == "WARN" for alert in alerts):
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
        if mount.ro and mount.mount not in ("/boot", "/boot/efi"):
            alerts.append(Alert("CRIT", "mount", "%s is mounted read-only" % mount.mount))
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
        busy = ["%s %s" % (a.name, a.sync_action) for a in snapshot.raid if a.sync_action in _ARRAY_BUSY]
        if level and busy:
            alerts.append(Alert("INFO", "psi", "I/O pressure some/60s %.1f%% (expected while %s runs)"
                                % (mem.psi_io, ", ".join(busy))))
        elif level:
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
    slow = snapshot.slow
    if slow is None:
        return []
    if not slow.services.available:
        return [Alert("INFO", "services", slow.services.note or "OpenRC status unavailable")]
    return [Alert("CRIT", "services", "%s is %s (runlevel %s)" % (e.name, e.state, e.runlevel))
            for e in slow.services.bad]


# Rebuild-type syncs: they write parity/mirrors rather than compare, so mismatch_cnt is noise.
_REBUILDS = ("resync", "recover", "reshape")
# Anything that keeps every member disk busy.
_ARRAY_BUSY = _REBUILDS + ("check", "repair")


def _check_raid(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    for a in snapshot.raid:
        if a.state == "inactive":
            alerts.append(Alert("CRIT", "raid", "%s is inactive (not assembled)" % a.name))
        elif a.degraded:
            failed = (" — failed: " + ", ".join(a.failed)) if a.failed else ""
            alerts.append(Alert("CRIT", "raid", "%s %s is degraded [%s]%s" % (a.name, a.level, a.bitmap, failed)))
        if a.sync_action in ("resync", "recover", "reshape") and a.progress is not None:
            eta = (" eta " + a.eta) if a.eta else ""
            alerts.append(Alert("WARN", "raid", "%s %s %.1f%%%s" % (a.name, a.sync_action, a.progress, eta)))
        if a.mismatch_cnt and a.sync_action not in _REBUILDS and a.last_sync_action not in _REBUILDS:
            alerts.append(Alert("WARN", "raid", "%s scrub found %d mismatched sectors" % (a.name, a.mismatch_cnt)))
    return alerts


def _check_smart(snapshot: Snapshot, th: Thresholds, samples: List[dict]) -> List[Alert]:
    slow = snapshot.slow
    if slow is None:
        return []
    alerts: List[Alert] = []
    unavailable = [r for r in slow.smart if not r.available]
    if unavailable:
        notes = sorted({r.note or "unavailable" for r in unavailable})
        alerts.append(Alert("INFO", "smart", "SMART %s (%s)" % ("; ".join(notes), ", ".join(r.device for r in unavailable))))
    for r in slow.smart:
        if not r.available:
            continue
        if r.passed is False:
            alerts.append(Alert("CRIT", "smart", "%s SMART health check FAILED" % r.device))
        counts = [(name, getattr(r, name)) for name in ("reallocated", "pending", "uncorrectable")]
        bad = [(name, value) for name, value in counts if value]
        if bad:
            growing = [name for name, _ in bad if smart_growing(samples, r.device, name)]
            level = "CRIT" if growing else "WARN"
            text = ", ".join("%s %d" % (name, value) for name, value in bad)
            alerts.append(Alert(level, "smart", "%s bad sectors: %s%s" % (
                r.device, text, " (growing)" if growing else "")))
        if r.temp_c is not None:
            level = level_for(r.temp_c, th.temp_warn, th.temp_crit)
            if level:
                alerts.append(Alert(level, "temp", "%s temperature %d°C" % (r.device, r.temp_c)))
    return alerts


def _check_full(snapshot: Snapshot, th: Thresholds, samples: List[dict]) -> List[Alert]:
    alerts: List[Alert] = []
    for mount in snapshot.mounts:
        days = predict_full_days(samples, mount.mount)
        if days is None:
            continue
        if days < th.full_crit_days:
            level = "CRIT"
        elif days < th.full_warn_days:
            level = "WARN"
        else:
            continue
        alerts.append(Alert(level, "full", "%s predicted full in %.0f day(s)" % (mount.mount, days)))
    return alerts


def _parse_when(when: str) -> Optional[float]:
    try:
        return time.mktime(time.strptime(when, "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def _check_klog(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    slow = snapshot.slow
    if slow is None or not slow.klog.available:
        return []
    cutoff = time.time() - th.klog_hours * 3600
    counts: Dict[str, int] = {}
    for err in slow.klog.errors:
        stamp = _parse_when(err.when)
        if stamp is not None and stamp < cutoff:
            continue
        counts[err.device] = counts.get(err.device, 0) + 1
    if not counts:
        return []
    text = ", ".join("%s %d" % item for item in counts.items())
    return [Alert("WARN", "klog", "kernel disk/I-O errors in last %.0fh: %s (srvctl errors)" % (th.klog_hours, text))]


def _check_portage(snapshot: Snapshot, th: Thresholds) -> List[Alert]:
    slow = snapshot.slow
    if slow is None:
        return []
    p = slow.portage
    alerts: List[Alert] = []
    if p.sync_age_days is not None:
        level = level_for(p.sync_age_days, th.sync_warn_days, th.sync_crit_days)
        if level:
            alerts.append(Alert(level, "sync", "last emerge --sync %.0f day(s) ago" % p.sync_age_days))
    if p.pending_updates:
        alerts.append(Alert("INFO", "updates", "%d package(s) pending in @world" % p.pending_updates))
    if p.glsa:
        alerts.append(Alert("WARN", "glsa", "%d GLSA advisory(ies) affect this system: %s"
                            % (len(p.glsa), ", ".join(p.glsa[:4]))))
    if p.cfg_updates:
        alerts.append(Alert("WARN", "config", "%d config update(s) pending (run dispatch-conf): %s"
                            % (len(p.cfg_updates), ", ".join(p.cfg_updates[:3]))))
    if p.kernel_mismatch:
        alerts.append(Alert("WARN", "kernel", p.kernel_mismatch))
    for note in p.notes:
        alerts.append(Alert("INFO", "gentoo", note))
    return alerts


def evaluate(snapshot: Snapshot, cfg: AppConfig, samples: Optional[List[dict]] = None) -> List[Alert]:
    th = cfg.thresholds
    samples = samples or []
    alerts: List[Alert] = []
    alerts.extend(_check_raid(snapshot, th))
    alerts.extend(_check_smart(snapshot, th, samples))
    alerts.extend(_check_disk(snapshot, th))
    alerts.extend(_check_full(snapshot, th, samples))
    alerts.extend(_check_klog(snapshot, th))
    alerts.extend(_check_cpu(snapshot, th))
    alerts.extend(_check_memory(snapshot, th))
    alerts.extend(_check_services(snapshot, th))
    alerts.extend(_check_portage(snapshot, th))
    order = {"CRIT": 0, "WARN": 1, "INFO": 2}
    return sorted(alerts, key=lambda a: order.get(a.level, 3))


def exit_code(alerts: List[Alert]) -> int:
    return {"CRIT": 2, "WARN": 1}.get(overall(alerts), 0)
