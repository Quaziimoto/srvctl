"""Block devices: list whole disks and decide which may join a RAID array."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Set

from ..util import have, run_cmd, safe_read

LSBLK_ARGS = ["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,MODEL,SERIAL,ROTA,TYPE,FSTYPE,MOUNTPOINTS"]
_VIRTUAL_PREFIXES = ("zram", "ram", "loop", "md", "dm-", "sr", "fd")


@dataclass
class Disk:
    name: str = ""
    path: str = ""
    size: int = 0
    model: str = ""
    serial: str = ""
    rota: bool = False
    children: List[str] = field(default_factory=list)
    fstype: str = ""
    mountpoints: List[str] = field(default_factory=list)


@dataclass
class Eligibility:
    disk: Disk
    ok: bool
    reason: str = ""


def _mounts(node) -> List[str]:
    found = [m for m in (node.get("mountpoints") or []) if m]
    for child in node.get("children") or []:
        found.extend(_mounts(child))
    return found


def _names(node) -> List[str]:
    names = []
    for child in node.get("children") or []:
        names.append(child.get("name", ""))
        names.extend(_names(child))
    return names


def parse_lsblk(json_text: str) -> List[Disk]:
    try:
        data = json.loads(json_text or "{}")
    except ValueError:
        return []
    disks = []
    for node in data.get("blockdevices", []):
        name = node.get("name") or ""
        if node.get("type") != "disk" or name.startswith(_VIRTUAL_PREFIXES):
            continue
        disks.append(Disk(
            name=name,
            path=node.get("path") or "/dev/" + name,
            size=int(node.get("size") or 0),
            model=(node.get("model") or "").strip(),
            serial=(node.get("serial") or "").strip(),
            rota=bool(node.get("rota")),
            children=_names(node),
            fstype=node.get("fstype") or "",
            mountpoints=_mounts(node),
        ))
    return disks


def _reason(disk: Disk, md_members: Dict[str, str], swaps: Set[str], signatures: Dict[str, str]) -> str:
    mounts = disk.mountpoints
    if "/" in mounts:
        return "system disk (holds /)"
    if "/boot" in mounts or "/boot/efi" in mounts:
        return "system disk (holds /boot)"
    if "[SWAP]" in mounts or ({disk.name, *disk.children} & swaps):
        return "holds swap"
    for name in [disk.name] + disk.children:
        if name in md_members:
            return "in array " + md_members[name]
    if mounts:
        return "mounted at " + mounts[0]
    if disk.children:
        return "has partitions"
    if disk.fstype:
        return "has %s signature" % disk.fstype
    if signatures.get(disk.name):
        return "has %s signature" % signatures[disk.name]
    return ""


def classify_disks(disks: List[Disk], md_members: Dict[str, str], swaps: Set[str],
                   signatures: Dict[str, str]) -> List[Eligibility]:
    out = []
    for disk in disks:
        reason = _reason(disk, md_members, swaps, signatures)
        out.append(Eligibility(disk=disk, ok=not reason, reason=reason))
    return out


def normalize_device(name: str, resolve=os.path.realpath) -> str:
    name = name.strip()
    if not name.startswith("/"):
        name = "/dev/" + name
    return os.path.basename(resolve(name))


def parse_swaps(text: str) -> Set[str]:
    lines = (text or "").splitlines()[1:]
    return {os.path.basename(line.split()[0]) for line in lines if line.split()}


def parse_wipefs(json_text: str) -> str:
    try:
        entries = json.loads(json_text or "{}").get("signatures", [])
    except ValueError:
        return ""
    return entries[0].get("type", "") if entries else ""


def list_disks(runner=run_cmd, md_members: Dict[str, str] = None) -> List[Eligibility]:
    rc, out, _ = runner(LSBLK_ARGS)
    disks = parse_lsblk(out if rc == 0 else "")
    signatures: Dict[str, str] = {}
    if have("wipefs"):
        for disk in disks:
            if not disk.children and not disk.fstype:
                rc, out, _ = runner(["wipefs", "-n", "-J", disk.path])
                if rc == 0:
                    signatures[disk.name] = parse_wipefs(out)
    return classify_disks(disks, md_members or {}, parse_swaps(safe_read("/proc/swaps")), signatures)
