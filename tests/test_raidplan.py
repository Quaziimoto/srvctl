import pytest

from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.model import RaidArray
from srvctl.raidplan import (
    MIN_DISKS,
    PlanError,
    next_md_name,
    plan_add,
    plan_create,
    plan_remove,
    plan_replace,
    plan_scrub,
    scrub_cron_line,
    suggest_level,
)

TB = 1000204886016


def disk(name, size=TB, ok=True, reason=""):
    return Eligibility(disk=Disk(name=name, path="/dev/" + name, size=size), ok=ok, reason=reason)


def argvs(plan):
    return [s.argv for s in plan.steps if s.argv]


def test_suggest_level():
    assert [suggest_level(n) for n in (2, 3, 4, 6)] == ["raid1", "raid5", "raid10", "raid10"]


def test_min_disks():
    assert MIN_DISKS == {"raid0": 2, "raid1": 2, "raid5": 3, "raid6": 4, "raid10": 4}


def test_next_md_name():
    assert next_md_name([]) == "md0"
    assert next_md_name(["md0", "md2"]) == "md1"
    assert next_md_name(["md127"]) == "md0"


def test_create_raid1_steps():
    plan = plan_create("raid1", [disk("sdb"), disk("sdc")], fs="ext4", mountpoint="/srv/data", md_name="md0")
    assert plan.device == "/dev/md0"
    assert plan.confirm_tokens == ["sdb", "sdc"]
    assert argvs(plan) == [
        ["mdadm", "--create", "/dev/md0", "--run", "--metadata=1.2", "--level=1", "--raid-devices=2",
         "--bitmap=internal", "/dev/sdb", "/dev/sdc"],
        ["mkfs.ext4", "-L", "md0", "/dev/md0"],
        ["mkdir", "-p", "/srv/data"],
        ["mount", "/srv/data"],
        ["rc-update", "add", "mdraid", "boot"],
        ["rc-service", "mdraid", "start"],
        ["rc-update", "add", "mdadm", "default"],
        ["rc-service", "mdadm", "start"],
    ]
    edits = [s.edit for s in plan.steps if s.edit]
    assert edits == [
        ("/etc/fstab", "UUID={UUID} /srv/data ext4 defaults,nofail 0 2"),
        ("/etc/mdadm.conf", "{ARRAY}"),
        ("/etc/mdadm.conf", "MAILADDR root"),
    ]
    # fstab entry must come after mkfs and before mount
    kinds = [("edit:" + s.edit[0]) if s.edit else s.argv[0] for s in plan.steps]
    assert kinds.index("edit:/etc/fstab") > kinds.index("mkfs.ext4")
    assert kinds.index("edit:/etc/fstab") < kinds.index("mount")


def test_create_skip_rules():
    plan = plan_create("raid1", [disk("sdb"), disk("sdc")], fs="xfs", mountpoint="/srv/data", md_name="md0")
    skips = {s.edit[1]: s.skip_if for s in plan.steps if s.edit}
    assert skips["UUID={UUID} /srv/data xfs defaults,nofail 0 2"] == r"^\S+\s+/srv/data/?\s"
    assert skips["{ARRAY}"] == r"^ARRAY\s+/dev/md0\b"
    assert skips["MAILADDR root"] == r"^\s*(MAILADDR|PROGRAM)\s"
    assert ["mkfs.xfs", "-L", "md0", "/dev/md0"] in argvs(plan)


def test_create_without_fs_has_no_fs_steps():
    plan = plan_create("raid5", [disk("sdb"), disk("sdc"), disk("sdd")], fs=None, mountpoint=None, md_name="md1")
    cmds = [a[0] for a in argvs(plan)]
    assert "mkfs.ext4" not in cmds and "mount" not in cmds
    assert not any(s.edit and s.edit[0] == "/etc/fstab" for s in plan.steps)
    assert "--level=5" in argvs(plan)[0]


def test_create_refuses_boot_disk():
    with pytest.raises(PlanError) as err:
        plan_create("raid1", [disk("sda", ok=False, reason="system disk (holds /)"), disk("sdb")], "ext4", "/srv", "md0")
    assert "sda" in str(err.value) and "system disk (holds /)" in str(err.value)


def test_create_too_few_disks():
    with pytest.raises(PlanError) as err:
        plan_create("raid5", [disk("sdb"), disk("sdc")], None, None, "md0")
    assert "raid5 needs at least 3 disks" in str(err.value)


def test_create_duplicate_disk():
    with pytest.raises(PlanError):
        plan_create("raid1", [disk("sdb"), disk("sdb")], None, None, "md0")


def test_create_unknown_fs_and_level():
    with pytest.raises(PlanError):
        plan_create("raid1", [disk("sdb"), disk("sdc")], "btrfs", "/srv", "md0")
    with pytest.raises(PlanError):
        plan_create("raid7", [disk("sdb"), disk("sdc")], None, None, "md0")


def test_create_mount_requires_fs_and_absolute_path():
    with pytest.raises(PlanError):
        plan_create("raid1", [disk("sdb"), disk("sdc")], None, "/srv", "md0")
    with pytest.raises(PlanError):
        plan_create("raid1", [disk("sdb"), disk("sdc")], "ext4", "srv", "md0")


def test_size_mismatch_warning():
    plan = plan_create("raid1", [disk("sdb"), disk("sdc", size=TB // 2)], None, None, "md0")
    assert any("limited to the smallest disk" in w for w in plan.warnings)


def test_raid0_warning():
    plan = plan_create("raid0", [disk("sdb"), disk("sdc")], None, None, "md0")
    assert any("no redundancy" in w for w in plan.warnings)


def healthy():
    return RaidArray(name="md0", level="raid1", state="active", members=["sdb", "sdc"], bitmap="UU")


def test_add_disk():
    plan = plan_add(healthy(), disk("sdd"))
    assert argvs(plan) == [["mdadm", "/dev/md0", "--add", "/dev/sdd"]]
    assert plan.confirm_tokens == ["sdd"]
    assert any("spare" in w for w in plan.warnings)


def test_add_refuses_ineligible():
    with pytest.raises(PlanError):
        plan_add(healthy(), disk("sda", ok=False, reason="system disk (holds /)"))


def test_remove_fails_then_removes():
    plan = plan_remove(healthy(), "sdc")
    assert argvs(plan) == [["mdadm", "/dev/md0", "--fail", "/dev/sdc"], ["mdadm", "/dev/md0", "--remove", "/dev/sdc"]]
    assert any("degraded" in w for w in plan.warnings)


def test_remove_already_failed_skips_fail():
    array = RaidArray(name="md0", level="raid1", members=["sdb"], failed=["sdc"], bitmap="U_", degraded=True)
    assert argvs(plan_remove(array, "sdc")) == [["mdadm", "/dev/md0", "--remove", "/dev/sdc"]]


def test_remove_refuses_last_redundancy():
    array = RaidArray(name="md0", level="raid1", members=["sdb"], failed=["sdc"], bitmap="U_", degraded=True)
    with pytest.raises(PlanError) as err:
        plan_remove(array, "sdb")
    assert "would destroy" in str(err.value)
    with pytest.raises(PlanError):
        plan_remove(RaidArray(name="md0", level="raid0", members=["sdb", "sdc"]), "sdb")


def test_remove_unknown_member():
    with pytest.raises(PlanError):
        plan_remove(healthy(), "sdz")


def test_replace_steps():
    plan = plan_replace(healthy(), "sdc", disk("sdd"))
    assert argvs(plan) == [
        ["mdadm", "/dev/md0", "--add", "/dev/sdd"],
        ["mdadm", "/dev/md0", "--replace", "/dev/sdc", "--with", "/dev/sdd"],
    ]
    assert plan.confirm_tokens == ["sdc", "sdd"]


def test_replace_failed_member_removes_then_adds():
    array = RaidArray(name="md0", level="raid1", members=["sdb"], failed=["sdc"], bitmap="U_", degraded=True)
    assert argvs(plan_replace(array, "sdc", disk("sdd"))) == [
        ["mdadm", "/dev/md0", "--remove", "/dev/sdc"],
        ["mdadm", "/dev/md0", "--add", "/dev/sdd"],
    ]


def test_scrub():
    plan = plan_scrub(healthy())
    assert [s.write for s in plan.steps] == [("/sys/block/md0/md/sync_action", "check")]
    assert plan.confirm_tokens == ["md0"]


def test_scrub_cron_line():
    assert scrub_cron_line("md0") == "0 3 1 * * root echo check > /sys/block/md0/md/sync_action"


def test_md_members():
    from srvctl.raidplan import md_members

    arrays = [RaidArray(name="md0", members=["sdb"], failed=["sdc"], spares=["sdd"]),
              RaidArray(name="md1", members=["sde"])]
    assert md_members(arrays) == {"sdb": "md0", "sdc": "md0", "sdd": "md0", "sde": "md1"}
