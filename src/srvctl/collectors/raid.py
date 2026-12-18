"""Parse Linux software RAID (md) arrays from ``/proc/mdstat``."""

from __future__ import annotations

import re
from typing import List

from ..model import RaidArray
from ..util import safe_read

_LEVEL_RE = re.compile(r"\b(raid[0-6])\b", re.IGNORECASE)
_BLOCKS_RE = re.compile(r"^(\d+)\s+blocks\b")


def read_raid() -> List[RaidArray]:
    return parse_mdstat(safe_read("/proc/mdstat"))


def parse_mdstat(text: str) -> List[RaidArray]:
    if not text:
        return []
    arrays: List[RaidArray] = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            current = None
            continue
        if " : " in line:
            name, _, rest = line.partition(" : ")
            name = name.strip()
            if not name.startswith("md"):
                current = None
                continue
            state = rest.split()[0] if rest.split() else ""
            match = _LEVEL_RE.search(rest)
            level = match.group(1).lower() if match else ""
            devices = len(re.findall(r"\b[a-z]+d[a-z]+\d*\[\d+\]", rest))
            current = RaidArray(
                name=name,
                level=level,
                state=state,
                devices=devices,
            )
            arrays.append(current)
            continue
        if current is not None:
            match = _BLOCKS_RE.match(line)
            if match:
                current.size = int(match.group(1)) * 1024
    return arrays
