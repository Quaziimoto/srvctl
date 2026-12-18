"""Disk health from ``smartctl -j`` (smartmontools)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import List, Optional

from ..util import have, run_cmd

INSTALL_NOTE = "unavailable — install sys-apps/smartmontools"


@dataclass
class SmartReport:
    device: str = ""
    available: bool = False
    passed: Optional[bool] = None
    temp_c: Optional[int] = None
    reallocated: Optional[int] = None
    pending: Optional[int] = None
    uncorrectable: Optional[int] = None
    power_on_hours: Optional[int] = None
    error_log_count: int = 0
    note: str = ""


def _attr(table, attr_id) -> Optional[int]:
    for row in table:
        if row.get("id") == attr_id:
            raw = row.get("raw", {}).get("value")
            return int(raw) if raw is not None else None
    return None


def parse_smartctl_json(device: str, text: str) -> SmartReport:
    try:
        data = json.loads(text or "")
    except ValueError:
        return SmartReport(device=device, note="smartctl output unreadable")
    report = SmartReport(device=device, available=True)
    status = data.get("smart_status")
    if isinstance(status, dict) and "passed" in status:
        report.passed = bool(status["passed"])
    report.temp_c = (data.get("temperature") or {}).get("current")
    report.power_on_hours = (data.get("power_on_time") or {}).get("hours")
    table = (data.get("ata_smart_attributes") or {}).get("table") or []
    if table:
        report.reallocated = _attr(table, 5)
        report.pending = _attr(table, 197)
        report.uncorrectable = _attr(table, 198)
        if report.power_on_hours is None:
            report.power_on_hours = _attr(table, 9)
        if report.temp_c is None:
            report.temp_c = _attr(table, 194)
    report.error_log_count = int(((data.get("ata_smart_error_log") or {}).get("summary") or {}).get("count") or 0)
    nvme = data.get("nvme_smart_health_information_log")
    if nvme:
        report.uncorrectable = nvme.get("media_errors")
        if report.temp_c is None:
            report.temp_c = nvme.get("temperature")
        if report.power_on_hours is None:
            report.power_on_hours = nvme.get("power_on_hours")
        report.error_log_count = int(nvme.get("num_err_log_entries") or 0)
    return report


def read_smart(devices: List[str], runner=run_cmd, root: bool = False) -> List[SmartReport]:
    if not have("smartctl"):
        return [SmartReport(device=d, note=INSTALL_NOTE) for d in devices]
    if not root:
        return [SmartReport(device=d, note="needs root") for d in devices]
    reports = []
    for dev in devices:
        # smartctl's exit status is a bitmask that is non-zero for failing disks; parse anyway.
        _, out, _ = runner(["smartctl", "-j", "-H", "-A", "-l", "error", "/dev/" + dev])
        reports.append(parse_smartctl_json(dev, out))
    return reports
