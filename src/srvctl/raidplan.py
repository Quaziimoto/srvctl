"""Build reviewable step lists for every command that changes disks or arrays.

Nothing here touches the system: a Plan is printed, confirmed, then handed to
the executor.  Placeholders resolved by the executor at run time:
``{UUID}`` (filesystem UUID of the new array) and ``{ARRAY}`` (the
``mdadm --detail --brief`` line for it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .collectors.blockdev import Eligibility
from .model import RaidArray

MIN_DISKS = {"raid0": 2, "raid1": 2, "raid5": 3, "raid6": 4, "raid10": 4}
FILESYSTEMS = ("ext4", "xfs")
FSTAB = "/etc/fstab"
MDADM_CONF = "/etc/mdadm.conf"
# Arrays that still hold all data with one member gone.
_REDUNDANT = ("raid1", "raid5", "raid6", "raid10")


class PlanError(Exception):
    pass


@dataclass
class Step:
    description: str
    argv: Optional[List[str]] = None
    edit: Optional[Tuple[str, str]] = None  # (path, line to append)
    write: Optional[Tuple[str, str]] = None  # (path, content), e.g. sysfs
    skip_if: Optional[str] = None  # regex: skip the edit if any existing line matches


@dataclass
class Plan:
    title: str
    steps: List[Step] = field(default_factory=list)
    confirm_tokens: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    device: str = ""


def md_members(arrays: List[RaidArray]) -> Dict[str, str]:
    """Map every member, failed and spare device to the name of its array."""
    members = {}
    for a in arrays:
        for dev in a.members + a.failed + a.spares:
            members[dev] = a.name
    return members


def suggest_level(n: int) -> str:
    if n <= 2:
        return "raid1"
    if n == 3:
        return "raid5"
    return "raid10"


def next_md_name(existing: List[str]) -> str:
    used = set(existing)
    n = 0
    while "md%d" % n in used:
        n += 1
    return "md%d" % n


def _require_eligible(disks: List[Eligibility]) -> None:
    for e in disks:
        if not e.ok:
            raise PlanError("%s cannot be used: %s" % (e.disk.name, e.reason))


def _human(size: int) -> str:
    return "%.0f GB" % (size / 1e9)


def plan_create(level: str, disks: List[Eligibility], fs: Optional[str], mountpoint: Optional[str],
                md_name: str) -> Plan:
    if level not in MIN_DISKS:
        raise PlanError("unknown RAID level %r (choose %s)" % (level, ", ".join(MIN_DISKS)))
    names = [e.disk.name for e in disks]
    if len(set(names)) != len(names):
        raise PlanError("the same disk was given twice")
    if len(disks) < MIN_DISKS[level]:
        raise PlanError("%s needs at least %d disks (got %d)" % (level, MIN_DISKS[level], len(disks)))
    if level == "raid10" and len(disks) % 2:
        raise PlanError("raid10 needs an even number of disks")
    _require_eligible(disks)
    if fs is not None and fs not in FILESYSTEMS:
        raise PlanError("unsupported filesystem %r (choose ext4 or xfs)" % fs)
    if mountpoint is not None:
        if fs is None:
            raise PlanError("a mount point needs a filesystem (--fs ext4 or --fs xfs)")
        if not mountpoint.startswith("/") or mountpoint == "/":
            raise PlanError("mount point must be an absolute path other than /")
        mountpoint = mountpoint.rstrip("/")

    dev = "/dev/" + md_name
    plan = Plan(title="Create %s %s from %s" % (md_name, level, ", ".join(names)),
                confirm_tokens=names, device=dev)
    sizes = [e.disk.size for e in disks if e.disk.size]
    if sizes and max(sizes) > min(sizes) * 1.01:
        plan.warnings.append("disk sizes differ: the array is limited to the smallest disk, %s each" % _human(min(sizes)))
    if level == "raid0":
        plan.warnings.append("raid0 has no redundancy: one failed disk loses everything")
    plan.warnings.append("ALL DATA on %s will be destroyed" % ", ".join("/dev/" + n for n in names))

    plan.steps.append(Step(
        "create the array (initial sync runs in the background; the array is usable meanwhile)",
        argv=["mdadm", "--create", dev, "--run", "--metadata=1.2", "--level=" + level[4:],
              "--raid-devices=%d" % len(disks), "--bitmap=internal"] + ["/dev/" + n for n in names],
    ))
    if fs:
        plan.steps.append(Step("make an %s filesystem" % fs, argv=["mkfs." + fs, "-L", md_name, dev]))
    if mountpoint:
        plan.steps.append(Step("create the mount point", argv=["mkdir", "-p", mountpoint]))
        plan.steps.append(Step(
            "add to /etc/fstab (nofail: boot continues if the array is missing)",
            edit=(FSTAB, "UUID={UUID} %s %s defaults,nofail 0 2" % (mountpoint, fs)),
            skip_if=r"^\S+\s+%s/?\s" % re.escape(mountpoint),
        ))
        plan.steps.append(Step("mount it", argv=["mount", mountpoint]))
    plan.steps.append(Step("record the array in /etc/mdadm.conf", edit=(MDADM_CONF, "{ARRAY}"),
                           skip_if=r"^ARRAY\s+%s\b" % re.escape(dev)))
    plan.steps.append(Step("give the mdadm monitor somewhere to report (local root mail)",
                           edit=(MDADM_CONF, "MAILADDR root"), skip_if=r"^\s*(MAILADDR|PROGRAM)\s"))
    plan.steps.append(Step("assemble arrays at boot", argv=["rc-update", "add", "mdraid", "boot"]))
    plan.steps.append(Step("mark array assembly started (the array is already up; otherwise it shows as stopped)",
                           argv=["rc-service", "mdraid", "start"]))
    plan.steps.append(Step("start array monitoring at boot", argv=["rc-update", "add", "mdadm", "default"]))
    plan.steps.append(Step("start array monitoring now", argv=["rc-service", "mdadm", "start"]))
    return plan


def plan_add(array: RaidArray, new: Eligibility) -> Plan:
    _require_eligible([new])
    dev = "/dev/" + array.name
    plan = Plan(title="Add %s to %s" % (new.disk.name, array.name), confirm_tokens=[new.disk.name], device=dev)
    if array.degraded:
        plan.warnings.append("%s is degraded: it will start rebuilding onto %s right away" % (array.name, new.disk.name))
    else:
        plan.warnings.append("%s is healthy: %s becomes a hot spare" % (array.name, new.disk.name))
    plan.warnings.append("ALL DATA on /dev/%s will be destroyed" % new.disk.name)
    plan.steps.append(Step("add the disk", argv=["mdadm", dev, "--add", "/dev/" + new.disk.name]))
    return plan


def plan_remove(array: RaidArray, member: str) -> Plan:
    dev = "/dev/" + array.name
    if member not in array.members + array.failed + array.spares:
        raise PlanError("%s is not part of %s" % (member, array.name))
    active = member in array.members
    if active and (array.level not in _REDUNDANT or array.degraded):
        raise PlanError("removing %s would destroy %s (%s%s); replace a failed disk first"
                        % (member, array.name, array.level, ", already degraded" if array.degraded else ""))
    plan = Plan(title="Remove %s from %s" % (member, array.name), confirm_tokens=[member], device=dev)
    if active:
        plan.warnings.append("%s will run degraded (less or no redundancy) until a disk is added" % array.name)
    if member not in array.failed:
        plan.steps.append(Step("mark the disk failed", argv=["mdadm", dev, "--fail", "/dev/" + member]))
    plan.steps.append(Step("remove it from the array", argv=["mdadm", dev, "--remove", "/dev/" + member]))
    return plan


def plan_replace(array: RaidArray, old: str, new: Eligibility) -> Plan:
    _require_eligible([new])
    dev = "/dev/" + array.name
    if old not in array.members + array.failed:
        raise PlanError("%s is not an active or failed member of %s" % (old, array.name))
    plan = Plan(title="Replace %s with %s in %s" % (old, new.disk.name, array.name),
                confirm_tokens=[old, new.disk.name], device=dev)
    plan.warnings.append("ALL DATA on /dev/%s will be destroyed" % new.disk.name)
    newdev = "/dev/" + new.disk.name
    if old in array.failed:
        plan.steps.append(Step("remove the failed disk", argv=["mdadm", dev, "--remove", "/dev/" + old]))
        plan.steps.append(Step("add the new disk (rebuild starts)", argv=["mdadm", dev, "--add", newdev]))
    else:
        plan.steps.append(Step("add the new disk as a spare", argv=["mdadm", dev, "--add", newdev]))
        plan.steps.append(Step("copy onto it, then retire the old disk (redundancy kept throughout)",
                               argv=["mdadm", dev, "--replace", "/dev/" + old, "--with", newdev]))
    return plan


def plan_scrub(array: RaidArray) -> Plan:
    plan = Plan(title="Scrub %s (read and compare every block)" % array.name,
                confirm_tokens=[array.name], device="/dev/" + array.name)
    plan.warnings.append("a scrub slows disk I/O while it runs; progress shows in srvctl status")
    plan.steps.append(Step("start a check", write=("/sys/block/%s/md/sync_action" % array.name, "check")))
    return plan


def scrub_cron_line(md_name: str) -> str:
    return "0 3 1 * * root echo check > /sys/block/%s/md/sync_action" % md_name
