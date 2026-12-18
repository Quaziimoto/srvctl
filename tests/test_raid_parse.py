import os

from srvctl.collectors.raid import parse_mdadm_detail, parse_mdstat

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name)) as fh:
        return fh.read()


def by_name(arrays, name):
    return next(a for a in arrays if a.name == name)


def test_mdstat_degraded():
    a = by_name(parse_mdstat(fixture("mdstat_degraded.txt")), "md0")
    assert a.level == "raid1"
    assert a.degraded is True
    assert a.failed == ["sdc"]
    assert a.members == ["sdb"]
    assert a.bitmap == "U_"
    assert a.size == 976630464 * 1024


def test_mdstat_recovery_progress():
    a = by_name(parse_mdstat(fixture("mdstat_recovery.txt")), "md1")
    assert a.sync_action == "recover"
    assert a.progress == 42.3
    assert a.eta == "12.5min"
    assert a.degraded is True


def test_mdstat_nvme_and_md127():
    a = by_name(parse_mdstat(fixture("mdstat_nvme.txt")), "md127")
    assert a.members == ["nvme0n1", "nvme1n1"]
    assert a.degraded is False
    assert a.sync_action == "idle"
    assert a.progress is None


def test_mdstat_spare():
    a = by_name(parse_mdstat(fixture("mdstat_nvme.txt")), "md2")
    assert a.level == "raid10"
    assert a.spares == ["sdf"]
    assert a.members == ["sdb", "sdc", "sdd", "sde"]


def test_mdstat_inactive():
    a = by_name(parse_mdstat(fixture("mdstat_nvme.txt")), "md3")
    assert a.state == "inactive"
    assert a.spares == ["sdg"]


def test_mdadm_detail_parse():
    d = parse_mdadm_detail(fixture("mdadm_detail_degraded.txt"))
    assert d["uuid"] == "3f1c2a9e:5b7d4e21:9a8c6f10:2e4b7d93"
    assert d["state"] == "clean, degraded"
    assert d["level"] == "raid1"
    assert d["members"] == ["sdb"]
    assert d["failed"] == ["sdc"]
    assert d["spares"] == []
