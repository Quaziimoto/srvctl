"""systemd service, failed-unit and timer collection."""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from ..model import ServiceEntry, ServiceReport
from ..util import have, run_cmd


TRANSIENT_UNIT_SUFFIXES = (".scope", ".slice", ".device")
TRANSIENT_UNIT_PREFIXES = ("session-", "run-user-", "user-runtime-dir@")


def _is_transient_unit(name: str) -> bool:
    return name.endswith(TRANSIENT_UNIT_SUFFIXES) or name.startswith(TRANSIENT_UNIT_PREFIXES)


def parse_failed_units(text: str) -> List[str]:
    """Extract unit names from ``systemctl --failed --plain --no-legend``.

    Runtime scopes/slices (e.g. per-login ``session-N.scope``) go away on
    their own and would otherwise turn every SSH session into a CRIT alert.
    """
    units: List[str] = []
    for line in text.splitlines():
        stripped = line.strip().lstrip("\u25cf\u2716* ").strip()
        if not stripped:
            continue
        name = stripped.split()[0]
        if "." in name and not name.startswith("UNIT") and not _is_transient_unit(name):
            units.append(name)
    return units


def parse_show_output(text: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def parse_timers(text: str) -> List[Tuple[str, str]]:
    """Parse ``systemctl list-timers --no-legend`` into (unit, next) pairs."""
    timers: List[Tuple[str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] == "NEXT":
            continue
        unit = None
        for part in parts:
            if part.endswith(".timer"):
                unit = part
                break
        if not unit:
            continue
        # The first four columns are the NEXT timestamp (e.g. Fri 2026-12-11
        # 15:00:00 UTC); keep them short for panel display.
        next_text = " ".join(parts[:4])
        timers.append((unit, next_text))
    return timers


class ServiceCollector:
    def __init__(self, watched: List[str]) -> None:
        self.watched = watched
        self._last: Optional[ServiceReport] = None
        self._last_at = 0.0
        self._ttl = 10.0

    def collect(self, force: bool = False) -> ServiceReport:
        now = time.monotonic()
        if not force and self._last is not None and now - self._last_at < self._ttl:
            return self._last
        if not have("systemctl"):
            report = ServiceReport(available=False)
            self._last, self._last_at = report, now
            return report

        failed: List[str] = []
        rc, out, _ = run_cmd(
            ["systemctl", "--failed", "--plain", "--no-legend", "--no-pager"],
            timeout=5,
        )
        if rc == 0:
            failed = parse_failed_units(out)

        entries: List[ServiceEntry] = []
        for name in self.watched:
            rc, out, _ = run_cmd(
                ["systemctl", "show", "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "--", name],
                timeout=5,
            )
            values = parse_show_output(out) if rc == 0 else {}
            entries.append(
                ServiceEntry(
                    name=name,
                    load_state=values.get("LoadState", "unknown"),
                    active=values.get("ActiveState", "unknown"),
                    sub=values.get("SubState", ""),
                )
            )

        timers: List[Tuple[str, str]] = []
        rc, out, _ = run_cmd(
            ["systemctl", "list-timers", "--all", "--no-legend", "--no-pager"],
            timeout=5,
        )
        if rc == 0:
            timers = parse_timers(out)

        report = ServiceReport(
            available=True,
            failed=failed,
            watched=entries,
            timers=timers[:6],
        )
        self._last, self._last_at = report, now
        return report
