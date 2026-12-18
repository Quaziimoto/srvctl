"""Normal RAID activity must not raise alerts."""

from srvctl.checks import evaluate
from srvctl.collectors.klog import parse_dmesg
from srvctl.collectors.raid import _read_sysfs
from srvctl.config import AppConfig
from srvctl.model import RaidArray, Snapshot, SystemInfo


def make_snapshot(raid=(), psi_io=None):
    s = Snapshot(system=SystemInfo(cpu_count=4))
    s.mem.total, s.mem.used, s.mem.psi_io = 1000, 100, psi_io
    s.raid = list(raid)
    return s

STATUS_LINES = """\
md/raid:md0: device sdb operational as raid disk 0
md/raid:md0: raid level 6 active with 6 out of 6 devices, algorithm 2
md/raid:md0: not clean -- starting background reconstruction
md: resync of RAID array md0
"""

ERROR_LINES = """\
md/raid:md0: Disk failure on sdf, disabling device.
md/raid:md0: read error not correctable (sector 1234 on sdg).
md/raid:md0: not enough operational devices (3/6 failed)
md/raid1:md1: Disk failure on sdc, disabling device.
md: kicking non-fresh sdd from array!
"""


def raid_alerts(array):
    return [a for a in evaluate(make_snapshot(raid=[array]), AppConfig()) if a.source == "raid"]


def test_md_status_lines_are_not_errors():
    assert parse_dmesg(STATUS_LINES) == []


def test_md_error_lines_are_errors():
    found = parse_dmesg(ERROR_LINES)
    assert len(found) == 5
    assert [e.device for e in found][:2] == ["sdf", "sdg"]


def test_mismatch_ignored_during_resync():
    alerts = raid_alerts(RaidArray(name="md0", sync_action="resync", progress=4.5, mismatch_cnt=16965288))
    assert [a.message for a in alerts if "mismatched" in a.message] == []
    assert len(alerts) == 1  # the resync progress warning itself stays


def test_mismatch_ignored_after_resync_finished():
    assert raid_alerts(RaidArray(name="md0", last_sync_action="resync", mismatch_cnt=16965288)) == []


def test_mismatch_reported_after_check():
    alerts = raid_alerts(RaidArray(name="md0", last_sync_action="check", mismatch_cnt=128))
    assert [a.level for a in alerts] == ["WARN"]
    assert "128 mismatched" in alerts[0].message


def test_io_pressure_during_resync_is_info():
    snap = make_snapshot(raid=[RaidArray(name="md0", sync_action="resync", progress=4.5)],
                         psi_io=29.9)
    psi = [a for a in evaluate(snap, AppConfig()) if a.source == "psi"]
    assert [a.level for a in psi] == ["INFO"]
    assert "md0 resync" in psi[0].message


def test_io_pressure_without_sync_still_warns():
    snap = make_snapshot(raid=[RaidArray(name="md0")],
                         psi_io=29.9)
    assert [a.level for a in evaluate(snap, AppConfig()) if a.source == "psi"] == ["WARN"]


def test_last_sync_action_read_from_sysfs(tmp_path):
    md = tmp_path / "md0" / "md"
    md.mkdir(parents=True)
    (md / "sync_action").write_text("idle\n")
    (md / "last_sync_action").write_text("resync\n")
    (md / "mismatch_cnt").write_text("42\n")
    array = RaidArray(name="md0")
    _read_sysfs(array, str(tmp_path))
    assert (array.last_sync_action, array.mismatch_cnt) == ("resync", 42)
