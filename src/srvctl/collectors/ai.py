"""Collect locally installed/loaded Ollama models (optional).

The Ollama HTTP API on localhost is preferred: it is fast, needs no
subprocess, and exposes model family / size / quantisation.  If the API is
unreachable we fall back to parsing ``ollama list`` / ``ollama ps``.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from typing import List, Optional

from ..model import AIModel, AIReport
from ..util import have, run_cmd

_MODEL_LINE = re.compile(
    r"^(\S+)\s+(\S+)\s+([\d.]+)\s*([KMGTP]B)\s+(.*)$", re.IGNORECASE
)


def _human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1000 or unit == "TB":
            return ("%.0f %s" if num >= 10 or unit == "B" else "%.1f %s") % (num, unit)
        num /= 1000.0
    return "?"


def _known(value) -> str:
    value = str(value or "").strip()
    return "" if value.lower() in ("unknown", "none", "n/a") else value


def parse_ollama_list(text: str) -> List[AIModel]:
    """Parse ``ollama list`` output into installed models."""
    models: List[AIModel] = []
    for line in text.splitlines()[1:]:
        line = line.strip()
        if not line or line.lower().startswith("name"):
            continue
        match = _MODEL_LINE.match(line)
        if not match:
            continue
        models.append(
            AIModel(
                name=match.group(1),
                size="%s %s" % (match.group(3), match.group(4).upper()),
                loaded=False,
            )
        )
    return models


def parse_ollama_ps(text: str) -> List[AIModel]:
    """Parse ``ollama ps`` output into currently loaded models."""
    models: List[AIModel] = []
    for line in text.splitlines()[1:]:
        line = line.strip()
        if not line or line.lower().startswith("name"):
            continue
        match = _MODEL_LINE.match(line)
        if not match:
            continue
        tail = match.group(5).strip()
        proc = re.match(r"^(\d+%(?:/\d+%)?\s+\S+)", tail)
        models.append(
            AIModel(
                name=match.group(1),
                size="%s %s" % (match.group(3), match.group(4).upper()),
                loaded=True,
                processor=proc.group(1) if proc else tail[:16],
                until=tail,
            )
        )
    return models


def parse_api_tags(payload: dict) -> List[AIModel]:
    models: List[AIModel] = []
    for item in payload.get("models") or []:
        details = item.get("details") or {}
        models.append(
            AIModel(
                name=item.get("name") or item.get("model") or "?",
                size=_human_size(float(item.get("size") or 0)),
                family=details.get("family") or "",
                params=details.get("parameter_size") or "",
                quant=_known(details.get("quantization_level")),
            )
        )
    return models


def parse_api_ps(payload: dict) -> List[AIModel]:
    models: List[AIModel] = []
    for item in payload.get("models") or []:
        details = item.get("details") or {}
        size = float(item.get("size") or 0)
        vram = float(item.get("size_vram") or 0)
        if size and vram >= size * 0.99:
            processor = "100% GPU"
        elif vram:
            processor = "%d%% GPU" % round(vram / size * 100.0)
        else:
            processor = "100% CPU"
        models.append(
            AIModel(
                name=item.get("name") or item.get("model") or "?",
                size=_human_size(size),
                loaded=True,
                processor=processor,
                until=(item.get("expires_at") or "")[11:16],
                family=details.get("family") or "",
                params=details.get("parameter_size") or "",
                quant=_known(details.get("quantization_level")),
                context=int(item.get("context_length") or 0),
            )
        )
    return models


def _base_url() -> str:
    host = os.environ.get("OLLAMA_HOST", "").strip() or "127.0.0.1:11434"
    if "://" not in host:
        host = "http://" + host
    host = host.replace("://0.0.0.0", "://127.0.0.1")
    return host.rstrip("/")


def _get_json(url: str, timeout: float) -> Optional[dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - localhost only
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


class AICollector:
    """Cached Ollama inventory; cheap enough to call on every fast tick."""

    def __init__(self, ttl: float = 5.0) -> None:
        self.ttl = ttl
        self._cached: Optional[AIReport] = None
        self._at = 0.0
        self._tags_at = 0.0
        self._installed = have("ollama")

    def collect(self) -> AIReport:
        now = time.monotonic()
        if self._cached is not None and now - self._at < self.ttl:
            return self._cached
        report = self._collect_api(now)
        if report is None:
            report = self._collect_cli()
        self._cached = report
        self._at = now
        return report

    def _collect_api(self, now: float) -> Optional[AIReport]:
        base = _base_url()
        ps = _get_json(base + "/api/ps", 0.4)
        if ps is None:
            return None
        report = AIReport(available=True, loaded=parse_api_ps(ps))
        # The installed-model list changes rarely, and every /api/tags call
        # makes Ollama re-inspect all models (logging template warnings), so
        # refresh it only every 5 minutes or when an unknown model is loaded.
        known = {m.name for m in self._cached.models} if self._cached is not None else set()
        unknown = any(model.name not in known for model in report.loaded)
        if known and not unknown and now - self._tags_at < 300:
            report.models = self._cached.models
            report.version = self._cached.version
        else:
            tags = _get_json(base + "/api/tags", 0.6)
            if tags is not None:
                report.models = parse_api_tags(tags)
            version = _get_json(base + "/api/version", 0.4)
            if version:
                report.version = str(version.get("version") or "")
            self._tags_at = now
        # Fill in family details for loaded models from the tag list.
        by_name = {model.name: model for model in report.models}
        for model in report.loaded:
            match = by_name.get(model.name)
            if match is not None:
                model.family = model.family or match.family
                model.params = model.params or match.params
                model.quant = model.quant or match.quant
        return report

    def _collect_cli(self) -> AIReport:
        if not self._installed:
            return AIReport(available=False, error="ollama not installed")
        report = AIReport(available=True)
        rc, out, err = run_cmd(["ollama", "list"], timeout=3)
        if rc != 0:
            return AIReport(available=False, error=(err or out).strip()[:80])
        report.models = parse_ollama_list(out)
        rc, out, _ = run_cmd(["ollama", "ps"], timeout=3)
        if rc == 0:
            report.loaded = parse_ollama_ps(out)
        return report
