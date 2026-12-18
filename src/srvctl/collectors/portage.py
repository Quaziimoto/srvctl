"""Gentoo maintenance state: sync age, pending @world updates, GLSAs, ._cfg files."""

from __future__ import annotations

import json
import os
import re
import time
from email.utils import parsedate_to_datetime
from typing import List, Optional

from ..model import PortageReport
from ..util import have, run_cmd, safe_read
from .kernel import kernel_mismatch

CACHE_PATH = "/var/lib/srvctl/portage.json"
TIMESTAMP_PATH = "/var/db/repos/gentoo/metadata/timestamp.chk"
_GLSA_RE = re.compile(r"\b(\d{6}-\d{2})\b")


def parse_timestamp_chk(text: str, now: float) -> Optional[float]:
    try:
        stamp = parsedate_to_datetime((text or "").strip()).timestamp()
    except (TypeError, ValueError, IndexError):
        return None
    return (now - stamp) / 86400.0


def parse_emerge_pretend(text: str) -> int:
    return len(re.findall(r"^\[ebuild", text or "", re.MULTILINE))


def parse_glsa(text: str) -> List[str]:
    seen: List[str] = []
    for gid in _GLSA_RE.findall(text or ""):
        if gid not in seen:
            seen.append(gid)
    return seen


def find_cfg_updates(root: str = "/etc") -> List[str]:
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            match = re.match(r"^\._cfg\d{4}_(.+)$", name)
            if match:
                found.append(os.path.join(dirpath, match.group(1)))
    return sorted(found)


class PortageCollector:
    def __init__(self, ttl: float = 3600.0, cache_path: str = CACHE_PATH, runner=run_cmd,
                 timestamp_path: str = TIMESTAMP_PATH, etc_root: str = "/etc") -> None:
        self.ttl = ttl
        self.cache_path = cache_path
        self.runner = runner
        self.timestamp_path = timestamp_path
        self.etc_root = etc_root

    def _load_cache(self) -> dict:
        try:
            with open(self.cache_path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _save_cache(self, data: dict) -> None:
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            with open(self.cache_path, "w") as fh:
                json.dump(data, fh)
        except OSError:
            pass

    def _pending(self, quick: bool, notes: List[str]) -> Optional[int]:
        cache = self._load_cache()
        fresh = time.time() - cache.get("t", 0) < self.ttl
        if "pending_updates" in cache and (fresh or quick):
            return cache["pending_updates"]
        if quick:
            return None
        if not have("emerge"):
            notes.append("emerge not found")
            return None
        rc, out, err = self.runner(["emerge", "-puDN", "--color=n", "@world"], timeout=600)
        if rc != 0 and "[ebuild" not in out:
            notes.append("emerge -puDN @world failed: " + (err.strip().splitlines() or ["?"])[-1])
            return None
        count = parse_emerge_pretend(out)
        self._save_cache({"t": time.time(), "pending_updates": count})
        return count

    def collect(self, quick: bool = False) -> PortageReport:
        notes: List[str] = []
        report = PortageReport(notes=notes)
        report.sync_age_days = parse_timestamp_chk(safe_read(self.timestamp_path), time.time())
        report.pending_updates = self._pending(quick, notes)
        if not have("glsa-check"):
            notes.append("glsa-check unavailable — install app-portage/gentoolkit")
        elif not quick:
            _, out, _ = self.runner(["glsa-check", "-t", "all"], timeout=300)
            report.glsa = parse_glsa(out)
        report.cfg_updates = find_cfg_updates(self.etc_root)
        report.kernel_mismatch = kernel_mismatch()
        return report
