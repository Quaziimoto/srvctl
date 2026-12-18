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
    workloads = snapshot.workloads
    if workloads.vms or workloads.ai or workloads.virt_services or workloads.containers:
        names = []
        for item in workloads.vms[:3]:
            names.append("VM " + item.name)
        for item in workloads.ai[:3]:
            label = item.name + (":" + item.detail if item.detail else "")
            names.append("AI " + label)
        lines.append(
            "Workloads %d VM(s), %d AI runtime(s), %d container(s)  %s"
            % (
                len(workloads.vms),
                len(workloads.ai),
                workloads.containers,
                ", ".join(names + workloads.virt_services[:2]),
            )
        )
    sensors = snapshot.sensors
    if sensors.temps:
        hottest = max(sensors.temps, key=lambda item: item.celsius)
        lines.append(
            "Sensors  max %.0fC (%s)  avg %.0fC  %d reading(s)"
            % (hottest.celsius, hottest.label, sensors.avg_temp or 0.0, len(sensors.temps))
        )
    if snapshot.raid:
        lines.append(
            "RAID     "
            + "  ".join(
                "%s %s %s %s" % (array.name, array.level, array.state, human_bytes(array.size) + "B")
                for array in snapshot.raid[:4]
            )
        )
    if snapshot.ai.available:
        ai = snapshot.ai
        if ai.models:
            loaded = {model.name for model in ai.loaded}
            names = ", ".join(
                model.name + ("*" if model.name in loaded else "") for model in ai.models[:3]
            )
            lines.append("AI       %d model(s)%s  %s" % (len(ai.models), " (loaded *)" if loaded else "", names))
    if snapshot.slow is not None:
        services = snapshot.slow.services
        if services.available:
            lines.append(
                "Services %d failed%s"
                % (
                    len(services.failed),
                    (": " + ", ".join(services.failed[:4])) if services.failed else "",
                )
            )
        updates = snapshot.slow.updates
        if updates.available:
            reboot = updates.reboot_required
            reboot_text = "unknown" if reboot is None else ("yes" if reboot else "no")
            lines.append(
                "Updates  %s package(s), %s security, reboot required: %s"
                % (
                    updates.updates if updates.updates is not None else "?",
                    updates.security if updates.security is not None else "?",
                    reboot_text,
                )
            )
        else:
            lines.append("Updates  n/a (%s)" % (updates.detail or "unavailable"))
        security = snapshot.slow.security
        lines.append(
            "Security SELinux %s  firewall %s  ssh fails(%s): %s"
            % (
                security.selinux,
                security.firewall,
                snapshot.slow.journal.window,
                "?" if security.failed_ssh is None else security.failed_ssh,
            )
        )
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


def services_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None or not slow.services.available:
        return "systemd information unavailable"
    services = slow.services
    lines = []
    lines.append("Failed units: %s" % (", ".join(services.failed) if services.failed else "none"))
    lines.append("")
    rows = [(entry.name, entry.load_state, entry.active, entry.sub) for entry in services.watched]
    if rows:
        lines.append(format_table(["WATCHED UNIT", "LOAD", "ACTIVE", "SUB"], rows))
    if services.timers:
        lines.append("")
        lines.append(format_table(["TIMER", "NEXT"], services.timers))
    return "\n".join(lines)


def logs_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None or not slow.journal.available:
        return "journald information unavailable"
    journal = slow.journal
    lines = [
        "Window %s, priority %s, %d line(s); failed SSH logins: %s; OOM events (24h): %s"
        % (
            journal.window,
            "configured",
            len(journal.lines),
            "?" if journal.failed_ssh is None else journal.failed_ssh,
            "?" if journal.oom is None else journal.oom,
        ),
        "",
    ]
    lines.extend(journal.lines)
    return "\n".join(lines)


def updates_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None or not slow.updates.available:
        detail = slow.updates.detail if slow is not None else "unavailable"
        return "package update information unavailable (%s)" % (detail or "unavailable")
    updates = slow.updates
    reboot = updates.reboot_required
    lines = [
        "Pending updates: %s" % ("?" if updates.updates is None else updates.updates),
        "Security updates: %s" % ("?" if updates.security is None else updates.security),
        "Reboot required: %s" % ("unknown" if reboot is None else ("yes" if reboot else "no")),
        "Services needing restart: %s"
        % ("?" if updates.restart_services is None else updates.restart_services),
    ]
    return "\n".join(lines)


def security_text(snapshot: Snapshot) -> str:
    slow = snapshot.slow
    if slow is None:
        return "security information unavailable"
    security = slow.security
    journal = slow.journal
    lines = [
        "SELinux: %s" % security.selinux,
        "Firewall: %s" % security.firewall,
        "Failed SSH logins (%s): %s"
        % (journal.window, "?" if security.failed_ssh is None else security.failed_ssh),
        "OOM events (24h): %s" % ("?" if journal.oom is None else journal.oom),
        "Failed systemd units: %d" % security.failed_units,
        "Listening sockets: %d" % security.listening,
        "Logged-in users: %s" % (", ".join(security.users) if security.users else "none"),
    ]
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
