"""Journald queries for recent errors, failed SSH logins and OOM events."""

from __future__ import annotations

import time
from typing import List, Optional

from ..model import JournalReport
from ..util import have, run_cmd


def parse_journal_output(text: str) -> List[str]:
    lines: List[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if line.startswith("-- "):
            continue
        lines.append(line)
    return lines


def count_matching(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


class LogCollector:
    def __init__(self, window: str, priority: str, max_lines: int) -> None:
        self.window = window
        self.priority = priority
        self.max_lines = max_lines
        self._last: Optional[JournalReport] = None
        self._last_at = 0.0
        self._ttl = 30.0

    def collect(self, force: bool = False) -> JournalReport:
        now = time.monotonic()
        if not force and self._last is not None and now - self._last_at < self._ttl:
            return self._last
        if not have("journalctl"):
            report = JournalReport(available=False, window=self.window)
            self._last, self._last_at = report, now
            return report

        rc, out, _ = run_cmd(
            [
                "journalctl",
                "--no-pager",
                "-o",
                "short-iso",
                "-p",
                self.priority,
                "--since",
                "-" + self.window,
                "-n",
                str(self.max_lines),
            ],
            timeout=10,
        )
        lines = parse_journal_output(out) if rc == 0 else []
        if rc != 0:
            report = JournalReport(available=False, window=self.window)
            self._last, self._last_at = report, now
            return report

        failed_ssh: Optional[int] = None
        rc, out, _ = run_cmd(
            [
                "journalctl",
                "--no-pager",
                "-o",
                "cat",
                "--since",
                "-" + self.window,
                "-g",
                "Failed password",
            ],
            timeout=10,
        )
        if rc == 0 or (rc == 1 and not out.strip()):
            failed_ssh = count_matching(out)

        oom: Optional[int] = None
        rc, out, _ = run_cmd(
            [
                "journalctl",
                "--no-pager",
                "-o",
                "cat",
                "-k",
                "--since",
                "-24h",
                "-g",
                "Out of memory",
            ],
            timeout=10,
        )
        if rc == 0 or (rc == 1 and not out.strip()):
            oom = count_matching(out)

        report = JournalReport(
            available=True,
            lines=lines[-self.max_lines:],
            failed_ssh=failed_ssh,
            oom=oom,
            window=self.window,
        )
        self._last, self._last_at = report, now
        return report
