"""Disk and I/O errors from the kernel log (dmesg, falling back to /var/log/messages)."""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Dict, List

from ..model import DiskError, KlogReport
from ..util import have, run_cmd, safe_read

_ERROR_RE = re.compile(
    r"I/O error|md/raid\d*:md\d+:.*(?:failure|error|not enough|cannot|failed)|kicking non-fresh"
    r"|blk_update_request|Buffer I/O|ata\d+(?:\.\d+)?:.*(?:error|failed)"
    r"|\[(?:sd[a-z]+|nvme\d+n\d+)\].*(?:FAILED|error)|nvme\d+.*(?:timeout|error)",
    re.IGNORECASE,
)
_DEVICE_RES = [
    re.compile(r"\bon (sd[a-z]+|nvme\d+n\d+)"),
    re.compile(r"\bdev (sd[a-z]+\d*|nvme\d+n\d+(?:p\d+)?|md\d+)"),
    re.compile(r"\[(sd[a-z]+|nvme\d+n\d+)\]"),
    re.compile(r"\b(md\d+)\b"),
    re.compile(r"\b(ata\d+)"),
    re.compile(r"\b(nvme\d+n?\d*)"),
]
_ISO_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\S*\s+(.*)$")


def _disk_of(dev: str) -> str:
    if dev.startswith("nvme"):
        return re.sub(r"p\d+$", "", dev)
    return re.sub(r"(sd[a-z]+)\d+$", r"\1", dev)


def _device(message: str) -> str:
    for regex in _DEVICE_RES:
        match = regex.search(message)
        if match:
            return _disk_of(match.group(1))
    return "unknown"


def parse_dmesg(text: str) -> List[DiskError]:
    out = []
    for line in (text or "").splitlines():
        match = _ISO_RE.match(line.strip())
        when, message = (match.group(1), match.group(2)) if match else ("", line.strip())
        if message and _ERROR_RE.search(message):
            out.append(DiskError(device=_device(message), when=when, message=message))
    return out


def group_by_device(errors: List[DiskError]) -> Dict[str, List[DiskError]]:
    groups: Dict[str, List[DiskError]] = OrderedDict()
    for err in errors:
        groups.setdefault(err.device, []).append(err)
    return groups


def collect_klog(runner=run_cmd, max_lines: int = 200) -> KlogReport:
    if have("dmesg"):
        rc, out, _ = runner(["dmesg", "--time-format", "iso"])
        if rc == 0 and out:
            return KlogReport(available=True, errors=parse_dmesg(out)[-max_lines:], source="dmesg")
    text = safe_read("/var/log/messages")
    if text:
        tail = "\n".join(text.splitlines()[-5000:])
        return KlogReport(available=True, errors=parse_dmesg(tail)[-max_lines:], source="/var/log/messages")
    return KlogReport(available=False, note="kernel log unreadable (needs root?)")
