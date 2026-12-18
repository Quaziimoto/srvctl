"""OpenRC service state from ``rc-status --all``."""

from __future__ import annotations

import re
from typing import List

from ..model import ServiceEntry, ServiceReport
from ..util import have, run_cmd

_RUNLEVEL_RE = re.compile(r"^(?:Dynamic )?Runlevel:\s*(\S+)")
_SERVICE_RE = re.compile(r"^\s+(\S+)\s+\[\s*(\w+)")
BAD_STATES = ("crashed", "stopped", "failed")
WATCHED_RUNLEVELS = ("sysinit", "boot", "default")


def parse_rc_status(text: str) -> List[ServiceEntry]:
    entries: List[ServiceEntry] = []
    runlevel = ""
    for line in (text or "").splitlines():
        match = _RUNLEVEL_RE.match(line)
        if match:
            runlevel = match.group(1).split("/")[0]
            continue
        match = _SERVICE_RE.match(line)
        if match:
            entries.append(ServiceEntry(name=match.group(1), runlevel=runlevel, state=match.group(2)))
    return entries


def bad_services(entries: List[ServiceEntry]) -> List[ServiceEntry]:
    return [e for e in entries if e.runlevel in WATCHED_RUNLEVELS and e.state in BAD_STATES]


def collect_services(runner=run_cmd) -> ServiceReport:
    if not have("rc-status"):
        return ServiceReport(available=False, note="rc-status not found (not OpenRC?)")
    rc, out, err = runner(["rc-status", "--all"])
    if rc != 0 and not out:
        return ServiceReport(available=False, note=err.strip() or "rc-status failed")
    entries = parse_rc_status(out)
    return ServiceReport(available=True, entries=entries, bad=bad_services(entries))
