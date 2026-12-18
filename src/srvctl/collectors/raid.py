"""Linux software RAID (md): parse ``/proc/mdstat``, sysfs and ``mdadm --detail``."""

from __future__ import annotations

import os
import re
from typing import Dict, List, Union

from ..model import RaidArray
from ..util import have, run_cmd, safe_read

_LEVEL_RE = re.compile(r"\b(raid(?:[0-6]|10)|linear)\b", re.IGNORECASE)
_MEMBER_RE = re.compile(r"(\S+?)\[(\d+)\](\([FSWR]\))?")
_BLOCKS_RE = re.compile(r"^(\d+)\s+blocks\b")
_BITMAP_RE = re.compile(r"\[([U_]+)\]\s*$")
_SYNC_RE = re.compile(r"\b(resync|recovery|check|repair|reshape)\s*=\s*([\d.]+)%")
_FINISH_RE = re.compile(r"finish=(\S+)")
_SYNC_NAMES = {"recovery": "recover", "resync": "resync", "check": "check",
               "repair": "repair", "reshape": "reshape"}


def parse_mdstat(text: str) -> List[RaidArray]:
    arrays: List[RaidArray] = []
    current = None
    for raw in (text or "").splitlines():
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
            words = rest.split()
            state = words[0] if words else ""
            match = _LEVEL_RE.search(rest)
            current = RaidArray(name=name, level=match.group(1).lower() if match else "", state=state)
            slots = []
            for dev, slot, flag in _MEMBER_RE.findall(rest):
                if flag == "(F)":
                    current.failed.append(dev)
                elif flag == "(S)":
                    current.spares.append(dev)
                else:
                    slots.append((int(slot), dev))
            current.members = [dev for _, dev in sorted(slots)]
            current.devices = len(current.members)
            arrays.append(current)
            continue
        if current is None:
            continue
        match = _BLOCKS_RE.match(line)
        if match:
            current.size = int(match.group(1)) * 1024
            bitmap = _BITMAP_RE.search(line)
            if bitmap:
                current.bitmap = bitmap.group(1)
                current.degraded = "_" in current.bitmap
            continue
        sync = _SYNC_RE.search(line)
        if sync:
            current.sync_action = _SYNC_NAMES[sync.group(1)]
            current.progress = float(sync.group(2))
            finish = _FINISH_RE.search(line)
            current.eta = finish.group(1) if finish else ""
    for array in arrays:
        if array.failed:
            array.degraded = True
    return arrays


def _dev_name(path: str) -> str:
    return os.path.basename(path)


def parse_mdadm_detail(text: str) -> Dict[str, Union[str, List[str]]]:
    out: Dict[str, Union[str, List[str]]] = {
        "uuid": "", "state": "", "level": "", "members": [], "failed": [], "spares": [],
    }
    in_table = False
    keys = {"UUID": "uuid", "State": "state", "Raid Level": "level"}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("Number") and "RaidDevice" in line:
            in_table = True
            continue
        if not in_table:
            key, sep, value = line.partition(" : ")
            if sep and key.strip() in keys:
                out[keys[key.strip()]] = value.strip()
            continue
        parts = line.split()
        if not parts or not parts[-1].startswith("/dev/"):
            continue
        dev = _dev_name(parts[-1])
        state = " ".join(parts[4:-1])
        if "faulty" in state:
            out["failed"].append(dev)
        elif "spare" in state and "rebuilding" not in state:
            out["spares"].append(dev)
        else:
            out["members"].append(dev)
    return out


def _read_sysfs(array: RaidArray, sys_root: str) -> None:
    base = os.path.join(sys_root, array.name, "md")
    action = safe_read(os.path.join(base, "sync_action")).strip()
    if action and array.progress is None:
        array.sync_action = action
    array.last_sync_action = safe_read(os.path.join(base, "last_sync_action")).strip()
    mismatch = safe_read(os.path.join(base, "mismatch_cnt")).strip()
    if mismatch.isdigit():
        array.mismatch_cnt = int(mismatch)


def read_raid(runner=run_cmd, root: bool = False, mdstat_path: str = "/proc/mdstat",
              sys_root: str = "/sys/block") -> List[RaidArray]:
    arrays = parse_mdstat(safe_read(mdstat_path))
    for array in arrays:
        _read_sysfs(array, sys_root)
        if root and have("mdadm"):
            rc, out, _ = runner(["mdadm", "--detail", "/dev/" + array.name])
            if rc == 0:
                array.uuid = str(parse_mdadm_detail(out)["uuid"])
    return arrays
