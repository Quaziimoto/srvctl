"""Plain-text, table and JSON renderers for non-interactive commands."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Dict, List, Sequence

from .checks import overall
from .config import AppConfig
from .model import Alert, Snapshot
from .util import human_bytes, human_rate, human_uptime

SCHEMA_VERSION = 1


def format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    align: str = "",
) -> str:
    """Render a simple aligned text table without third-party libraries."""
    cells = [list(map(str, row)) for row in rows]
    widths = [len(header) for header in headers]
    for row in cells:
        for idx, value in enumerate(row):
            if idx < len(widths):
                widths[idx] = max(widths[idx], len(value))

    def fmt(row: Sequence[str]) -> str:
        parts = []
        for idx, value in enumerate(row):
            if idx >= len(widths):
                parts.append(value)
                continue
            flag = align[idx] if idx < len(align) else "l"
            parts.append(value.rjust(widths[idx]) if flag == "r" else value.ljust(widths[idx]))
        return "  ".join(parts).rstrip()

    lines = [fmt(list(headers))]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend(fmt(row) for row in cells)
    return "\n".join(lines)


def top_procs(snapshot: Snapshot, key: str = "cpu", count: int = 5):
    procs = list(snapshot.procs)
    if key == "mem":
        procs.sort(key=lambda item: (-item.mem, -item.rss))
    elif key == "time":
        procs.sort(key=lambda item: -item.cpu_time)
    else:
        procs.sort(key=lambda item: (-item.cpu, -item.rss))
    return procs[:count]


def _proc_table(snapshot: Snapshot, key: str, count: int = 8) -> str:
    rows = []
    for proc in top_procs(snapshot, key, count):
        rows.append(
            (
                proc.pid,
                proc.user[:10],
                "%.1f" % proc.cpu,
                "%.1f" % proc.mem,
                human_bytes(proc.rss),
                proc.state,
                proc.cmd[:60],
            )
        )
    return format_table(
        ["PID", "USER", "CPU%", "MEM%", "RSS", "S", "COMMAND"],
        rows,
        "rrrrrl",
    )


def _alert_lines(alerts: List[Alert]) -> List[str]:
    if not alerts:
        return ["[OK] no threshold alerts"]
    return ["[%s] %s: %s" % (alert.level, alert.source, alert.message) for alert in alerts]


def raid_lines(arrays) -> List[str]:
    if not arrays:
        return ["RAID     no md arrays (create one: srvctl raid create)"]
    lines = []
    for a in arrays:
        flag = " DEGRADED" if a.degraded else (" INACTIVE" if a.state == "inactive" else "")
        size = (" " + human_bytes(a.size) + "B") if a.size else ""
        parts = ["%s %s %s [%s]%s%s" % (a.name, a.level or "?", a.state, a.bitmap or "-", flag, size)]
        if a.members:
            parts.append("members " + " ".join(a.members))
        if a.failed:
            parts.append("failed " + " ".join(a.failed))
        if a.spares:
            parts.append("spare " + " ".join(a.spares))
        lines.append("RAID     " + "  ".join(parts))
        if a.progress is not None:
            eta = (" eta " + a.eta) if a.eta else ""
            lines.append("         %s %.1f%%%s" % (a.sync_action, a.progress, eta))
        if a.mismatch_cnt:
            lines.append("         last scrub: %d mismatched sectors" % a.mismatch_cnt)
    return lines


def disk_health_lines(smart) -> List[str]:
    if not smart:
        return []
    missing = [r for r in smart if not r.available]
    cells = []
    for r in smart:
        if not r.available:
            continue
        health = {True: "PASSED", False: "FAILED", None: "?"}[r.passed]
        cell = "%s %s" % (r.device, health)
        if r.temp_c is not None:
            cell += " %d°C" % r.temp_c
        bad = [(n, getattr(r, n)) for n in ("reallocated", "pending", "uncorrectable") if getattr(r, n)]
        if bad:
            cell += " (" + ", ".join("%s %d" % item for item in bad) + ")"
        cells.append(cell)
    lines = []
    if cells:
        lines.append("Disks    " + "  ".join(cells))
    if missing:
        notes = sorted({r.note or "unavailable" for r in missing})
        lines.append("Disks    SMART %s: %s" % ("; ".join(notes), " ".join(r.device for r in missing)))
    return lines


def errors_text(snapshot: Snapshot) -> str:
    from .collectors.klog import group_by_device

    slow = snapshot.slow
    if slow is None:
        return "error information unavailable"
    groups = group_by_device(slow.klog.errors)
    smart_errors = {r.device: r.error_log_count for r in slow.smart if r.available and r.error_log_count}
    devices = sorted(set(groups) | set(smart_errors),
                     key=lambda d: (-len(groups.get(d, [])), -smart_errors.get(d, 0), d))
    lines = []
    if not slow.klog.available:
        lines.append("kernel log: %s" % (slow.klog.note or "unavailable"))
    if not devices:
        lines.append("No disk or I/O errors found (kernel log from %s)." % (slow.klog.source or "n/a"))
        return "\n".join(lines)
    for dev in devices:
        count = len(groups.get(dev, []))
        head = "%s (%d kernel error%s" % (dev, count, "" if count == 1 else "s")
        if dev in smart_errors:
            head += ", %d in SMART error log" % smart_errors[dev]
        lines.append(head + ")")
        for err in groups.get(dev, [])[-10:]:
            lines.append("  %s  %s" % (err.when or "?", err.message))
        if count > 10:
            lines.append("  … %d earlier line(s)" % (count - 10))
        lines.append("")
    return "\n".join(lines).rstrip()


def raid_list_text(arrays) -> str:
    if not arrays:
        return "No md arrays. Create one with: srvctl raid create"
    rows = []
    for a in arrays:
        sync = a.sync_action if a.progress is None else "%s %.1f%%" % (a.sync_action, a.progress)
        rows.append((a.name, a.level, a.state + (" degraded" if a.degraded else ""), a.bitmap or "-",
                     (human_bytes(a.size) + "B") if a.size else "?", " ".join(a.members), sync))
    return format_table(["ARRAY", "LEVEL", "STATE", "DISKS", "SIZE", "MEMBERS", "SYNC"], rows)


def disks_table(eligibility) -> str:
    rows = [(e.disk.name, "%.0f GB" % (e.disk.size / 1e9), e.disk.model or "?",
             "usable" if e.ok else "no: " + e.reason) for e in eligibility]
    return format_table(["DISK", "SIZE", "MODEL", "FOR RAID"], rows)


def status_text(snapshot: Snapshot, cfg: AppConfig, alerts: List[Alert]) -> str:
    system = snapshot.system
    cpu = snapshot.cpu
    mem = snapshot.mem
    lines: List[str] = []
    lines.append(
        "%s (%s)  up %s  load %.2f %.2f %.2f"
        % (
            system.hostname,
            system.os_name,
            human_uptime(system.uptime),
            system.load1,
            system.load5,
            system.load15,
        )
    )
    lines.append("Status: %s   %s" % (overall(alerts), system.chrony))
    lines.append("")
    lines.append("Alerts:")
    lines.extend("  " + line for line in _alert_lines(alerts))
    lines.append("")
    swap_pct = (mem.swap_used / mem.swap_total * 100.0) if mem.swap_total else 0.0
    lines.append(
        "CPU      %5.1f%%  %d cores  PSI %s  procs %d"
        % (
            cpu.total,
            system.cpu_count,
            ("%.1f%%" % cpu.psi) if cpu.psi is not None else "n/a",
            cpu.procs_total,
        )
    )
    lines.append(
        "Memory   %5.1f%%  %s / %s  available %s  swap %.0f%%"
        % (
            (mem.used / mem.total * 100.0) if mem.total else 0.0,
            human_bytes(mem.used),
            human_bytes(mem.total),
            human_bytes(mem.available),
            swap_pct,
        )
    )
    if snapshot.mounts:
        lines.append(
            "Disk     "
            + "  ".join("%s %.0f%%" % (mount.mount, mount.pct) for mount in snapshot.mounts[:5])
        )
    if snapshot.ifaces:
        iface = next(
            (item for item in snapshot.ifaces if item.name != "lo" and item.state == "up"),
            next((item for item in snapshot.ifaces if item.name != "lo"), snapshot.ifaces[0]),
        )
        lines.append(
            "Network  %s ↑%s ↓%s  TCP est %d listen %d time_wait %d"
            % (
                iface.name,
                human_rate(iface.tx_bps),
                human_rate(iface.rx_bps),
                snapshot.tcp.established,
                snapshot.tcp.listen,
                snapshot.tcp.time_wait,
            )
        )
    sensors = snapshot.sensors
    if sensors.temps:
        hottest = max(sensors.temps, key=lambda item: item.celsius)
        lines.append(
            "Sensors  max %.0fC (%s)  avg %.0fC  %d reading(s)"
            % (hottest.celsius, hottest.label, sensors.avg_temp or 0.0, len(sensors.temps))
        )
    lines.extend(raid_lines(snapshot.raid))
    if snapshot.slow is not None:
        lines.extend(disk_health_lines(snapshot.slow.smart))
    if snapshot.slow is not None:
        lines.extend(_slow_status_lines(snapshot.slow))
    return "\n".join(lines)


def cpu_text(snapshot: Snapshot) -> str:
    cpu = snapshot.cpu
    lines = [
        "CPU total %.1f%% over %d cores, load %.2f %.2f %.2f"
        % (
            cpu.total,
            snapshot.system.cpu_count,
            snapshot.system.load1,
            snapshot.system.load5,
            snapshot.system.load15,
        ),
        "PSI (some, 60s): %s"
        % (("%.1f%%" % cpu.psi) if cpu.psi is not None else "n/a"),
        "",
    ]
    if cpu.per_core:
        core_bits = ["cpu%d %.0f%%" % (idx, value) for idx, value in enumerate(cpu.per_core)]
        lines.append(" ".join(core_bits))
        lines.append("")
    lines.append("Top processes by CPU:")
    lines.append(_proc_table(snapshot, "cpu"))
    return "\n".join(lines)


def memory_text(snapshot: Snapshot) -> str:
    mem = snapshot.mem
    swap_pct = (mem.swap_used / mem.swap_total * 100.0) if mem.swap_total else 0.0
    lines = [
        "RAM      %s / %s (%.0f%%)  available %s"
        % (
            human_bytes(mem.used),
            human_bytes(mem.total),
            (mem.used / mem.total * 100.0) if mem.total else 0.0,
            human_bytes(mem.available),
        ),
        "Cache    %s  buffers %s  dirty %s"
        % (human_bytes(mem.cached), human_bytes(mem.buffers), human_bytes(mem.dirty)),
        "Swap     %s / %s (%.0f%%)  in %s  out %s"
        % (
            human_bytes(mem.swap_used),
            human_bytes(mem.swap_total),
            swap_pct,
            human_rate(mem.swap_in),
            human_rate(mem.swap_out),
        ),
        "PSI (some, 60s): %s" % (("%.1f%%" % mem.psi) if mem.psi is not None else "n/a"),
        "",
        "Top processes by memory:",
        _proc_table(snapshot, "mem"),
    ]
    return "\n".join(lines)


def disk_text(snapshot: Snapshot) -> str:
    lines: List[str] = []
    rows = []
    for mount in snapshot.mounts:
        rows.append(
            (
                mount.mount,
                mount.fstype,
                human_bytes(mount.total),
                human_bytes(mount.used),
                human_bytes(mount.free),
                "%.0f%%" % mount.pct,
                "%.0f%%" % mount.inode_pct if mount.inode_pct is not None else "-",
                "ro" if mount.ro else "rw",
            )
        )
    lines.append(
        format_table(
            ["MOUNT", "TYPE", "SIZE", "USED", "FREE", "USE%", "INODE%", "MODE"],
            rows,
            "llrrrrrl",
        )
    )
    if snapshot.diskio:
        lines.append("")
        io_rows = [
            (
                item.device,
                human_rate(item.read_bps),
                human_rate(item.write_bps),
                "%.1f" % item.read_iops,
                "%.1f" % item.write_iops,
                "%.0f%%" % item.util,
            )
            for item in snapshot.diskio
        ]
        lines.append(
            format_table(
                ["DEVICE", "READ", "WRITE", "R IOPS", "W IOPS", "BUSY"],
                io_rows,
                "lrrrrr",
            )
        )
    return "\n".join(lines)


def network_text(snapshot: Snapshot) -> str:
    rows = [
        (
            item.name,
            item.state,
            human_rate(item.rx_bps),
            human_rate(item.tx_bps),
            item.rx_err,
            item.tx_err,
            item.rx_drop,
            item.tx_drop,
        )
        for item in snapshot.ifaces
    ]
    text = format_table(
        ["IFACE", "STATE", "RX", "TX", "RXERR", "TXERR", "RXDROP", "TXDROP"],
        rows,
        "llrrrrrr",
    )
    tcp = snapshot.tcp
    text += "\n\nTCP sockets: established %d  listen %d  time_wait %d  close_wait %d  other %d  total %d" % (
        tcp.established,
        tcp.listen,
        tcp.time_wait,
        tcp.close_wait,
        tcp.other,
        tcp.total,
    )
    return text


def _slow_status_lines(slow) -> List[str]:
    lines = []
    services = slow.services
    if services.available:
        bad = ["%s (%s)" % (e.name, e.state) for e in services.bad]
        lines.append("Services %d problem(s)%s" % (len(bad), (": " + ", ".join(bad[:4])) if bad else ""))
    else:
        lines.append("Services n/a (%s)" % (services.note or "unavailable"))
    lines.append("Gentoo   " + portage_summary(slow.portage))
    return lines


def portage_summary(portage) -> str:
    sync = "?" if portage.sync_age_days is None else "%.0fd ago" % portage.sync_age_days
    pending = "?" if portage.pending_updates is None else str(portage.pending_updates)
    glsa = "n/a" if portage.glsa is None else str(len(portage.glsa))
    return "sync %s  updates %s  GLSA %s  ._cfg %d" % (sync, pending, glsa, len(portage.cfg_updates))


def services_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None or not slow.services.available:
        note = slow.services.note if slow is not None else ""
        return "OpenRC information unavailable" + (" (%s)" % note if note else "")
    services = slow.services
    bad = ", ".join("%s (%s)" % (e.name, e.state) for e in services.bad) or "none"
    lines = ["Problems: %s" % bad, ""]
    rows = [(e.name, e.runlevel, e.state) for e in services.entries]
    if rows:
        lines.append(format_table(["SERVICE", "RUNLEVEL", "STATE"], rows))
    return "\n".join(lines)


def logs_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None or not slow.klog.available:
        note = slow.klog.note if slow is not None else ""
        return "kernel log unavailable" + (" (%s)" % note if note else "")
    klog = slow.klog
    lines = ["%d disk/I-O error line(s) from %s" % (len(klog.errors), klog.source), ""]
    lines.extend("%s  %-8s %s" % (e.when, e.device, e.message) for e in klog.errors)
    return "\n".join(lines)


def updates_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None:
        return "Gentoo information unavailable"
    p = slow.portage
    lines = [
        "Last sync: %s" % ("unknown" if p.sync_age_days is None else "%.1f day(s) ago" % p.sync_age_days),
        "Pending @world updates: %s" % ("?" if p.pending_updates is None else p.pending_updates),
        "GLSA advisories: %s" % ("n/a" if p.glsa is None else (", ".join(p.glsa) or "none")),
        "Config updates (._cfg): %s" % (", ".join(p.cfg_updates) or "none"),
        "Kernel: %s" % (p.kernel_mismatch or "running kernel matches /usr/src/linux"),
    ]
    lines.extend("Note: " + n for n in p.notes)
    return "\n".join(lines)


def check_text(alerts: List[Alert]) -> str:
    status = overall(alerts)
    lines = ["[%s] srvctl check" % status]
    lines.extend(_alert_lines(alerts))
    return "\n".join(lines)


def _json_default(value):
    if isinstance(value, set):
        return sorted(value)
    return str(value)


def render_json(snapshot: Snapshot, alerts: List[Alert], extra: Dict | None = None) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "timestamp": snapshot.timestamp,
        "status": overall(alerts),
        "alerts": [asdict(alert) for alert in alerts],
        "host": snapshot.system.hostname,
        "snapshot": asdict(snapshot),
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload, indent=2, default=_json_default)


def render_alerts_json(alerts: List[Alert]) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "status": overall(alerts),
        "alerts": [asdict(alert) for alert in alerts],
    }
    return json.dumps(payload, indent=2)
