"""RHEL package update status using dnf and dnf-utils (best effort)."""

from __future__ import annotations

import re
import time
from typing import Optional

from ..model import UpdateReport
from ..util import have, run_cmd

_PACKAGE_LINE = re.compile(r"^\S+\.\S+\s+\S+\s+\S+$")


def parse_check_update(text: str) -> int:
    """Count package lines in ``dnf check-update`` output."""
    count = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("Last metadata", "Obsoleting", "Security:", "=", "-")):
            continue
        if _PACKAGE_LINE.match(stripped):
            count += 1
    return count


def parse_updateinfo(text: str) -> int:
    """Count advisory/package lines in ``dnf updateinfo list`` output."""
    count = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(("last metadata", "updating", "loaded plugins", "security:")):
            continue
        parts = stripped.split()
        if len(parts) >= 3:
            count += 1
    return count


class UpdateCollector:
    def __init__(self, enabled: str = "auto") -> None:
        self.enabled = enabled
        self._last: Optional[UpdateReport] = None
        self._last_at = 0.0
        self._ttl = 900.0  # dnf is expensive; refresh every 15 minutes.

    def _enabled(self) -> bool:
        if self.enabled in ("off", "false", "no", "0"):
            return False
        if self.enabled in ("on", "true", "yes", "1"):
            return have("dnf")
        return have("dnf")

    def cached(self) -> Optional[UpdateReport]:
        return self._last

    def collect(self, force: bool = False) -> UpdateReport:
        now = time.monotonic()
        if not force and self._last is not None and now - self._last_at < self._ttl:
            return self._last
        if not self._enabled():
            report = UpdateReport(available=False, detail="dnf not available or disabled")
            self._last, self._last_at = report, now
            return report

        updates: Optional[int] = None
        security: Optional[int] = None
        reboot: Optional[bool] = None
        restart_services: Optional[int] = None
        detail = ""

        rc, out, err = run_cmd(["dnf", "-q", "check-update"], timeout=60)
        if rc == 100:
            updates = parse_check_update(out)
        elif rc == 0:
            updates = 0
        else:
            detail = "dnf check-update failed"

        if updates is not None:
            rc, out, _ = run_cmd(
                ["dnf", "-q", "updateinfo", "list", "--security", "--available"],
                timeout=60,
            )
            if rc in (0, 1):
                security = parse_updateinfo(out)
            elif rc == 100:
                security = parse_updateinfo(out)

        if have("needs-restarting"):
            rc, _, _ = run_cmd(["needs-restarting", "-r"], timeout=20)
            if rc == 0:
                reboot = False
            elif rc == 1:
                reboot = True
            rc, out, _ = run_cmd(["needs-restarting"], timeout=20)
            if rc in (0, 1):
                restart_services = len(
                    [line for line in out.splitlines() if line.strip() and not line.lower().startswith("core")]
                )

        report = UpdateReport(
            available=updates is not None,
            updates=updates,
            security=security,
            reboot_required=reboot,
            restart_services=restart_services,
            detail=detail,
        )
        self._last, self._last_at = report, now
        return report
