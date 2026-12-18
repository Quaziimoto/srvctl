"""SELinux, firewalld and access posture (read-only)."""

from __future__ import annotations

import time
from typing import Optional

from ..model import JournalReport, SecurityReport
from ..util import have, run_cmd, safe_read


def selinux_mode() -> str:
    enforce = safe_read("/sys/fs/selinux/enforce").strip()
    if enforce in ("1", "0"):
        return "Enforcing" if enforce == "1" else "Permissive"
    if have("getenforce"):
        rc, out, _ = run_cmd(["getenforce"], timeout=2)
        if rc == 0 and out.strip():
            return out.strip()
    if not safe_read("/sys/fs/selinux"):
        return "unavailable"
    return "unknown"


def firewall_state() -> str:
    if have("firewall-cmd"):
        rc, out, _ = run_cmd(["firewall-cmd", "--state"], timeout=3)
        if rc == 0:
            return out.strip() or "running"
        return "not running"
    if have("ufw"):
        rc, out, _ = run_cmd(["ufw", "status"], timeout=3)
        if rc == 0:
            return "active" if "active" in out.lower() else "not running"
    if have("nft"):
        rc, out, _ = run_cmd(["nft", "list", "ruleset"], timeout=3)
        if rc == 0 and out.strip():
            return "nftables active"
    return "not installed"


class SecurityCollector:
    def __init__(self) -> None:
        self._last: Optional[SecurityReport] = None
        self._last_at = 0.0
        self._ttl = 30.0

    def collect(
        self,
        journal: JournalReport,
        users,
        listening: int,
        failed_units: int,
        force: bool = False,
    ) -> SecurityReport:
        now = time.monotonic()
        if not force and self._last is not None and now - self._last_at < self._ttl:
            # Refresh the cheap journal/access fields even when cached.
            self._last.failed_ssh = journal.failed_ssh
            self._last.users = list(users)
            self._last.listening = listening
            self._last.failed_units = failed_units
            return self._last

        report = SecurityReport(
            selinux=selinux_mode(),
            firewall=firewall_state(),
            failed_ssh=journal.failed_ssh,
            users=list(users),
            listening=listening,
            failed_units=failed_units,
        )
        self._last, self._last_at = report, now
        return report
