import unittest

from srvctl.checks import evaluate, level_for, overall
from srvctl.config import AppConfig, Thresholds
from srvctl.model import (
    Alert,
    CpuInfo,
    JournalReport,
    MemInfo,
    MountUsage,
    SecurityReport,
    ServiceEntry,
    ServiceReport,
    SlowReport,
    Snapshot,
    SystemInfo,
    TcpCounts,
    UpdateReport,
)


def make_snapshot(**kwargs):
    snapshot = Snapshot(
        system=SystemInfo(cpu_count=4, load1=0.1),
        cpu=CpuInfo(total=5.0),
        mem=MemInfo(total=1000, used=100, available=900),
        mounts=[MountUsage(mount="/", total=1000, used=100, free=900, pct=10.0)],
        tcp=TcpCounts(),
    )
    for key, value in kwargs.items():
        setattr(snapshot, key, value)
    return snapshot


def slow_with(**kwargs):
    slow = SlowReport(
        services=ServiceReport(available=True),
        journal=JournalReport(available=True),
        updates=UpdateReport(available=True),
        security=SecurityReport(selinux="Enforcing", firewall="running"),
    )
    for key, value in kwargs.items():
        setattr(slow, key, value)
    return slow


class LevelTests(unittest.TestCase):
    def test_levels(self):
        self.assertIsNone(level_for(10, 85, 95))
        self.assertEqual(level_for(85, 85, 95), "WARN")
        self.assertEqual(level_for(96, 85, 95), "CRIT")


class OverallTests(unittest.TestCase):
    def test_overall(self):
        self.assertEqual(overall([]), "OK")
        self.assertEqual(overall([Alert("WARN", "x", "y")]), "WARN")
        self.assertEqual(
            overall([Alert("WARN", "x", "y"), Alert("CRIT", "x", "z")]), "CRIT"
        )


class DiskCheckTests(unittest.TestCase):
    def test_disk_warn_and_crit(self):
        cfg = AppConfig()
        snapshot = make_snapshot(
            mounts=[MountUsage(mount="/var", total=100, used=86, free=14, pct=86.0)]
        )
        alerts = evaluate(snapshot, cfg)
        self.assertTrue(any(a.source == "disk" and a.level == "WARN" for a in alerts))

        snapshot.mounts[0].pct = 96.0
        alerts = evaluate(snapshot, cfg)
        self.assertTrue(any(a.source == "disk" and a.level == "CRIT" for a in alerts))

    def test_inode_threshold(self):
        cfg = AppConfig()
        snapshot = make_snapshot(
            mounts=[MountUsage(mount="/", total=100, used=10, free=90, pct=10.0, inode_pct=99.0)]
        )
        alerts = evaluate(snapshot, cfg)
        self.assertTrue(any(a.source == "inode" and a.level == "CRIT" for a in alerts))

    def test_read_only_mount(self):
        snapshot = make_snapshot(
            mounts=[MountUsage(mount="/data", total=100, used=10, free=90, pct=10.0, ro=True)]
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "mount" for a in alerts))


class MemoryCheckTests(unittest.TestCase):
    def test_ram_warn(self):
        snapshot = make_snapshot(mem=MemInfo(total=1000, used=900, available=100))
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "memory" and a.level == "WARN" for a in alerts))

    def test_swap_crit(self):
        snapshot = make_snapshot(
            mem=MemInfo(total=1000, used=100, available=900, swap_total=100, swap_used=99)
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "swap" and a.level == "CRIT" for a in alerts))


class CpuCheckTests(unittest.TestCase):
    def test_load_per_core(self):
        snapshot = make_snapshot(system=SystemInfo(cpu_count=2, load1=4.1))
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "load" and a.level == "CRIT" for a in alerts))

    def test_cpu_threshold(self):
        snapshot = make_snapshot(cpu=CpuInfo(total=99.5))
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "cpu" and a.level == "CRIT" for a in alerts))

    def test_psi_thresholds_from_config(self):
        cfg = AppConfig(thresholds=Thresholds(psi_cpu_crit=99.0, psi_mem_crit=99.0, psi_io_crit=99.0))
        snapshot = make_snapshot(
            cpu=CpuInfo(total=1.0, psi=70.0),
            mem=MemInfo(total=1000, used=100, available=900, psi=30.0, psi_io=60.0),
        )
        alerts = evaluate(snapshot, cfg)
        self.assertTrue(any(a.source == "psi" and "CPU" in a.message and a.level == "WARN" for a in alerts))
        self.assertTrue(any(a.source == "psi" and "memory" in a.message and a.level == "WARN" for a in alerts))
        self.assertTrue(any(a.source == "psi" and "I/O" in a.message and a.level == "WARN" for a in alerts))


class ServiceCheckTests(unittest.TestCase):
    def test_failed_unit_is_crit(self):
        snapshot = make_snapshot(slow=slow_with(services=ServiceReport(available=True, failed=["x.service"])))
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "services" and a.level == "CRIT" for a in alerts))

    def test_watched_stopped_is_warn(self):
        snapshot = make_snapshot(
            slow=slow_with(
                services=ServiceReport(
                    available=True,
                    watched=[ServiceEntry(name="sshd", load_state="loaded", active="inactive")],
                )
            )
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "service" and a.level == "WARN" for a in alerts))

    def test_missing_watched_unit_ignored(self):
        snapshot = make_snapshot(
            slow=slow_with(
                services=ServiceReport(
                    available=True,
                    watched=[ServiceEntry(name="nope", load_state="not-found", active="inactive")],
                )
            )
        )
        self.assertFalse(any(a.source == "service" for a in evaluate(snapshot, AppConfig())))


class SecurityAndUpdateCheckTests(unittest.TestCase):
    def test_selinux_permissive_and_firewall_down(self):
        snapshot = make_snapshot(
            slow=slow_with(security=SecurityReport(selinux="Permissive", firewall="not running"))
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "selinux" for a in alerts))
        self.assertTrue(any(a.source == "firewall" for a in alerts))

    def test_selinux_unavailable_ignored(self):
        snapshot = make_snapshot(
            slow=slow_with(security=SecurityReport(selinux="unavailable", firewall="not installed"))
        )
        self.assertFalse(any(a.source in ("selinux", "firewall") for a in evaluate(snapshot, AppConfig())))

    def test_failed_ssh_threshold(self):
        snapshot = make_snapshot(
            slow=slow_with(journal=JournalReport(available=True, failed_ssh=12, window="1h"))
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "access" for a in alerts))

    def test_oom_alert(self):
        snapshot = make_snapshot(
            slow=slow_with(journal=JournalReport(available=True, oom=1, window="1h"))
        )
        self.assertTrue(any(a.source == "oom" for a in evaluate(snapshot, AppConfig())))

    def test_security_updates_warn(self):
        snapshot = make_snapshot(
            slow=slow_with(updates=UpdateReport(available=True, updates=3, security=1, reboot_required=False))
        )
        alerts = evaluate(snapshot, AppConfig())
        self.assertTrue(any(a.source == "updates" and a.level == "WARN" for a in alerts))

    def test_updates_disabled_no_alerts(self):
        cfg = AppConfig(thresholds=Thresholds(updates_warn=False))
        snapshot = make_snapshot(
            slow=slow_with(updates=UpdateReport(available=True, updates=3, security=1, reboot_required=True))
        )
        self.assertFalse(any(a.source == "updates" for a in evaluate(snapshot, cfg)))


class ConfigThresholdTests(unittest.TestCase):
    def test_custom_thresholds_respected(self):
        cfg = AppConfig(thresholds=Thresholds(disk_warn=50, disk_crit=70))
        snapshot = make_snapshot(
            mounts=[MountUsage(mount="/", total=100, used=60, free=40, pct=60.0)]
        )
        alerts = evaluate(snapshot, cfg)
        self.assertTrue(any(a.source == "disk" and a.level == "WARN" for a in alerts))


if __name__ == "__main__":
    unittest.main()
