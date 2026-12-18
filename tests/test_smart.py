import os

import srvctl.collectors.smart as smart
from srvctl.collectors.smart import parse_smartctl_json, read_smart

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name)) as fh:
        return fh.read()


def test_smart_healthy():
    r = parse_smartctl_json("sdb", fixture("smartctl_healthy.json"))
    assert r.available and r.passed is True
    assert (r.temp_c, r.reallocated, r.pending, r.uncorrectable) == (34, 0, 0, 0)
    assert r.power_on_hours == 21034
    assert r.error_log_count == 0


def test_smart_failing_counts():
    r = parse_smartctl_json("sdc", fixture("smartctl_failing.json"))
    assert r.passed is False
    assert (r.reallocated, r.pending, r.uncorrectable) == (8, 2, 1)
    assert r.temp_c == 52
    assert r.error_log_count == 14


def test_smart_nvme():
    r = parse_smartctl_json("nvme0n1", fixture("smartctl_nvme.json"))
    assert r.passed is True
    assert r.temp_c == 41
    assert r.uncorrectable == 0
    assert r.reallocated is None
    assert r.power_on_hours == 5120
    assert r.error_log_count == 3


def test_smart_garbage_is_unavailable():
    r = parse_smartctl_json("sdx", "not json")
    assert r.available is False
    assert r.note == "smartctl output unreadable"


def test_smart_unavailable(monkeypatch):
    monkeypatch.setattr(smart, "have", lambda cmd: False)
    called = []
    reports = read_smart(["sdb"], runner=lambda a, **k: called.append(a), root=True)
    assert reports[0].available is False
    assert reports[0].note == "unavailable — install sys-apps/smartmontools"
    assert called == []


def test_smart_needs_root(monkeypatch):
    monkeypatch.setattr(smart, "have", lambda cmd: True)
    reports = read_smart(["sdb"], runner=lambda a, **k: (0, "", ""), root=False)
    assert reports[0].note == "needs root"
    assert reports[0].available is False


def test_smart_runs_smartctl(monkeypatch):
    monkeypatch.setattr(smart, "have", lambda cmd: True)
    seen = []

    def runner(args, **kw):
        seen.append(args)
        return 8, fixture("smartctl_failing.json"), ""

    reports = read_smart(["sdc"], runner=runner, root=True)
    assert seen == [["smartctl", "-j", "-H", "-A", "-l", "error", "/dev/sdc"]]
    assert reports[0].passed is False
