import json
import unittest

from srvctl.config import AppConfig
from srvctl.model import (
    Alert,
    CpuInfo,
    JournalReport,
    MemInfo,
    MountUsage,
    SecurityReport,
    ServiceReport,
    SlowReport,
    Snapshot,
    SystemInfo,
    TcpCounts,
    UpdateReport,
)
from srvctl.renderers import (
    check_text,
    cpu_text,
    disk_text,
    format_table,
    render_alerts_json,
    render_json,
    status_text,
)


def sample_snapshot():
    slow = SlowReport(
        services=ServiceReport(available=True, failed=["backup.service"]),
        journal=JournalReport(available=True, lines=["sshd failed password"], failed_ssh=3, window="1h"),
        updates=UpdateReport(available=True, updates=2, security=1, reboot_required=False),
        security=SecurityReport(
            selinux="Enforcing",
            firewall="running",
            failed_ssh=3,
            users=["admin"],
            listening=3,
            failed_units=1,
        ),
        chrony="synced (+0.1ms)",
    )
    return Snapshot(
        system=SystemInfo(hostname="host01", os_name="RHEL 9.8", uptime=90061.0, load1=0.4, cpu_count=4),
        cpu=CpuInfo(total=38.0, per_core=[20.0, 35.0, 42.0, 10.0], procs_running=2, procs_total=214),
        mem=MemInfo(total=16000000000, used=11200000000, available=4800000000, swap_total=4000000000, swap_used=200000000),
        mounts=[MountUsage(mount="/", total=100, used=72, free=28, pct=72.0, inode_pct=12.0)],
        tcp=TcpCounts(established=120, time_wait=22, listen=8),
        slow=slow,
    )


class TableTests(unittest.TestCase):
    def test_alignment_and_headers(self):
        text = format_table(["A", "BB"], [("x", "yy"), ("long", "z")], "lr")
        lines = text.splitlines()
        self.assertIn("A", lines[0])
        self.assertTrue(lines[3].startswith("long"))
        self.assertEqual(len(lines), 4)


class StatusTests(unittest.TestCase):
    def test_status_contains_sections(self):
        snapshot = sample_snapshot()
        alerts = [Alert("CRIT", "services", "1 failed unit: backup.service")]
        text = status_text(snapshot, AppConfig(), alerts)
        self.assertIn("Status: CRIT", text)
        self.assertIn("CPU", text)
        self.assertIn("Memory", text)
        self.assertIn("host01", text)
        self.assertIn("backup.service", text)

    def test_cpu_text_lists_processes_header(self):
        text = cpu_text(sample_snapshot())
        self.assertIn("Top processes by CPU", text)
        self.assertIn("PID", text)

    def test_disk_text_includes_io_header(self):
        text = disk_text(sample_snapshot())
        self.assertIn("MOUNT", text)


class JsonTests(unittest.TestCase):
    def test_render_json_is_valid_and_versioned(self):
        snapshot = sample_snapshot()
        alerts = [Alert("WARN", "updates", "1 security update")]
        payload = json.loads(render_json(snapshot, alerts))
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["status"], "WARN")
        self.assertEqual(payload["host"], "host01")
        self.assertIn("snapshot", payload)
        self.assertEqual(payload["snapshot"]["cpu"]["total"], 38.0)

    def test_alerts_json(self):
        payload = json.loads(render_alerts_json([Alert("CRIT", "x", "broken")]))
        self.assertEqual(payload["status"], "CRIT")
        self.assertEqual(payload["alerts"][0]["level"], "CRIT")

    def test_check_text(self):
        text = check_text([])
        self.assertIn("[OK]", text)
        self.assertIn("srvctl check", text)


if __name__ == "__main__":
    unittest.main()
