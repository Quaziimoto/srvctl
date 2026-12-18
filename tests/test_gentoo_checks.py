import time

from srvctl.checks import evaluate, exit_code, overall
from srvctl.config import AppConfig, Thresholds, load_config
from srvctl.model import (
    Alert,
    DiskError,
    KlogReport,
    MountUsage,
    PortageReport,
    RaidArray,
    SlowReport,
    SmartReport,
    Snapshot,
    SystemInfo,
)

DAY = 86400.0
GB = 1 << 30


def snap(**kw):
    s = Snapshot(system=SystemInfo(cpu_count=4))
    s.mem.total = 1000
    s.mem.used = 100
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def slow(**kw):
    r = SlowReport(portage=PortageReport(sync_age_days=1.0, glsa=[]))
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def find(alerts, source):
    return [a for a in alerts if a.source == source]


def levels(alerts, source):
    return [a.level for a in find(alerts, source)]


def test_degraded_is_crit():
    a = evaluate(snap(raid=[RaidArray(name="md0", degraded=True, failed=["sdc"], bitmap="U_")]), AppConfig())
    assert levels(a, "raid") == ["CRIT"]
    assert "md0" in find(a, "raid")[0].message and "sdc" in find(a, "raid")[0].message


def test_inactive_array_is_crit():
    a = evaluate(snap(raid=[RaidArray(name="md3", state="inactive")]), AppConfig())
    assert levels(a, "raid") == ["CRIT"]


def test_resync_is_warn():
    a = evaluate(snap(raid=[RaidArray(name="md0", sync_action="resync", progress=10.0, eta="90min")]), AppConfig())
    assert levels(a, "raid") == ["WARN"]
    assert "10.0%" in find(a, "raid")[0].message


def test_check_in_progress_is_not_alert():
    a = evaluate(snap(raid=[RaidArray(name="md0", sync_action="check", progress=10.0)]), AppConfig())
    assert levels(a, "raid") == []


def test_mismatch_warn():
    a = evaluate(snap(raid=[RaidArray(name="md0", mismatch_cnt=128)]), AppConfig())
    assert levels(a, "raid") == ["WARN"]


def test_smart_failed_crit():
    a = evaluate(snap(slow=slow(smart=[SmartReport(device="sdc", available=True, passed=False)])), AppConfig())
    assert "CRIT" in levels(a, "smart")


def test_realloc_warn_then_growing_crit():
    rep = SmartReport(device="sdc", available=True, passed=True, reallocated=8, pending=0)
    a = evaluate(snap(slow=slow(smart=[rep])), AppConfig())
    assert levels(a, "smart") == ["WARN"]
    history = [{"t": 0, "smart": {"sdc": {"reallocated": 4}}}, {"t": DAY, "smart": {"sdc": {"reallocated": 8}}}]
    a = evaluate(snap(slow=slow(smart=[rep])), AppConfig(), samples=history)
    assert levels(a, "smart") == ["CRIT"]


def test_temp_levels():
    for temp, expected in ((45, []), (52, ["WARN"]), (63, ["CRIT"])):
        rep = SmartReport(device="sdb", available=True, passed=True, temp_c=temp)
        assert levels(evaluate(snap(slow=slow(smart=[rep])), AppConfig()), "temp") == expected


def test_fs_usage_levels():
    for pct, expected in ((79.0, []), (81.0, ["WARN"]), (91.0, ["CRIT"])):
        s = snap(mounts=[MountUsage(mount="/srv", total=100, used=int(pct), pct=pct)])
        assert levels(evaluate(s, AppConfig()), "disk") == expected


def test_full_by_levels():
    def history(per_day_gb, free_gb):
        total = 1000 * GB
        start = total - free_gb * GB - per_day_gb * 4 * GB
        return [{"t": d * DAY, "fs": {"/srv": start + per_day_gb * d * GB}, "fs_total": {"/srv": total}}
                for d in range(5)]

    s = snap(mounts=[MountUsage(mount="/srv", total=1000 * GB, used=500 * GB, pct=50.0)])
    assert levels(evaluate(s, AppConfig(), samples=history(1, 100)), "full") == []        # 100 days
    assert levels(evaluate(s, AppConfig(), samples=history(5, 100)), "full") == ["WARN"]  # 20 days
    assert levels(evaluate(s, AppConfig(), samples=history(20, 100)), "full") == ["CRIT"]  # 5 days


def test_readonly_mount_crit():
    s = snap(mounts=[MountUsage(mount="/", total=100, used=10, pct=10.0, ro=True)])
    assert levels(evaluate(s, AppConfig()), "mount") == ["CRIT"]


def test_kernel_io_errors_warn():
    recent = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3600))
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3 * DAY))
    k = KlogReport(available=True, errors=[DiskError("sdc", recent, "I/O error"), DiskError("sdc", recent, "x"),
                                           DiskError("sdb", old, "old error")])
    a = evaluate(snap(slow=slow(klog=k)), AppConfig())
    assert levels(a, "klog") == ["WARN"]
    assert "sdc" in find(a, "klog")[0].message and "2" in find(a, "klog")[0].message
    assert "sdb" not in find(a, "klog")[0].message


def test_sync_age_levels():
    for age, expected in ((2.0, []), (8.0, ["WARN"]), (31.0, ["CRIT"])):
        p = PortageReport(sync_age_days=age, glsa=[])
        assert levels(evaluate(snap(slow=slow(portage=p)), AppConfig()), "sync") == expected


def test_pending_updates_info():
    p = PortageReport(sync_age_days=1.0, pending_updates=12, glsa=[])
    assert levels(evaluate(snap(slow=slow(portage=p)), AppConfig()), "updates") == ["INFO"]


def test_glsa_warn():
    p = PortageReport(sync_age_days=1.0, glsa=["202412-01"])
    assert levels(evaluate(snap(slow=slow(portage=p)), AppConfig()), "glsa") == ["WARN"]


def test_cfg_updates_warn():
    p = PortageReport(sync_age_days=1.0, glsa=[], cfg_updates=["/etc/ssh/sshd_config"])
    assert levels(evaluate(snap(slow=slow(portage=p)), AppConfig()), "config") == ["WARN"]


def test_kernel_mismatch_warn():
    p = PortageReport(sync_age_days=1.0, glsa=[], kernel_mismatch="running kernel a, but ...")
    assert levels(evaluate(snap(slow=slow(portage=p)), AppConfig()), "kernel") == ["WARN"]


def test_unavailable_tool_is_info_not_failure():
    p = PortageReport(sync_age_days=1.0, notes=["glsa-check unavailable — install app-portage/gentoolkit"])
    s = snap(slow=slow(portage=p, smart=[SmartReport(device="sdb", note="needs root")]))
    a = evaluate(s, AppConfig())
    assert set(a_.level for a_ in a) == {"INFO"}
    assert overall(a) == "OK"
    assert exit_code(a) == 0


def test_exit_codes():
    assert exit_code([]) == 0
    assert exit_code([Alert("INFO", "x", "y")]) == 0
    assert exit_code([Alert("WARN", "x", "y")]) == 1
    assert exit_code([Alert("WARN", "x", "y"), Alert("CRIT", "x", "z")]) == 2


def test_load_warn_at_twice_cores():
    s = snap(system=SystemInfo(cpu_count=4, load1=7.0))
    assert levels(evaluate(s, AppConfig()), "load") == []
    s.system.load1 = 8.5
    assert levels(evaluate(s, AppConfig()), "load") == ["WARN"]


def test_config_overrides_thresholds(tmp_path):
    path = tmp_path / "srvctl.conf"
    path.write_text("[thresholds]\ntemp_warn = 45\nfull_crit_days = 3\nsync_warn_days = 14\n")
    th = load_config(str(path)).thresholds
    assert (th.temp_warn, th.full_crit_days, th.sync_warn_days) == (45.0, 3.0, 14.0)
    assert th.disk_warn == 80.0


def test_defaults_match_spec():
    th = Thresholds()
    assert (th.disk_warn, th.disk_crit, th.inode_warn, th.inode_crit) == (80, 90, 80, 90)
    assert (th.temp_warn, th.temp_crit, th.full_warn_days, th.full_crit_days) == (50, 60, 30, 7)
    assert (th.sync_warn_days, th.sync_crit_days, th.load_warn_per_core) == (7, 30, 2.0)
