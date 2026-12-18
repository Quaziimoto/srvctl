import unittest

from srvctl.collectors.cpu import parse_cpu_stat
from srvctl.collectors.disk import parse_diskstats, parse_mounts
from srvctl.collectors.logs import parse_journal_output
from srvctl.collectors.memory import parse_meminfo, parse_vmstat
from srvctl.collectors.network import parse_net_dev, parse_tcp_counts
from srvctl.collectors.processes import parse_proc_stat, parse_statm
from srvctl.collectors.services import parse_failed_units, parse_show_output, parse_timers
from srvctl.collectors.updates import parse_check_update, parse_updateinfo


class CpuParserTests(unittest.TestCase):
    def test_aggregate_and_cores(self):
        text = (
            "cpu  100 0 100 800 0 0 0 0 0 0\n"
            "cpu0 50 0 50 400 0 0 0 0 0 0\n"
            "cpu1 50 0 50 400 0 0 0 0 0 0\n"
            "intr 12345\n"
        )
        parsed = parse_cpu_stat(text)
        self.assertEqual(parsed["cpu"], (200, 1000))
        self.assertEqual(parsed["cpu0"], (100, 500))
        self.assertNotIn("intr", parsed)

    def test_iowait_counts_as_idle(self):
        parsed = parse_cpu_stat("cpu  10 0 10 10 70 0 0 0\n")
        self.assertEqual(parsed["cpu"], (20, 100))


class MemoryParserTests(unittest.TestCase):
    def test_meminfo_to_bytes(self):
        text = (
            "MemTotal:       16000000 kB\n"
            "MemAvailable:    8000000 kB\n"
            "MemFree:         2000000 kB\n"
            "HugePages_Total:       0\n"
            "Dirty:               1024 kB\n"
        )
        values = parse_meminfo(text)
        self.assertEqual(values["MemTotal"], 16000000 * 1024)
        self.assertEqual(values["MemAvailable"], 8000000 * 1024)
        self.assertEqual(values["HugePages_Total"], 0)
        self.assertEqual(values["Dirty"], 1024 * 1024)

    def test_vmstat(self):
        values = parse_vmstat("pswpin 12\npswpout 3\npgfault 100\n")
        self.assertEqual(values["pswpin"], 12)
        self.assertEqual(values["pswpout"], 3)


class DiskParserTests(unittest.TestCase):
    def test_diskstats(self):
        line = "   8       0 sda 100 0 2000 10 50 0 1000 5 0 30 40 0\n"
        stats = parse_diskstats(line)
        self.assertEqual(stats["sda"]["reads"], 100)
        self.assertEqual(stats["sda"]["sectors_read"], 2000)
        self.assertEqual(stats["sda"]["writes"], 50)
        self.assertEqual(stats["sda"]["sectors_written"], 1000)
        self.assertEqual(stats["sda"]["io_ms"], 30)

    def test_short_diskstats_line_ignored(self):
        self.assertEqual(parse_diskstats("8 0 sda 1 2\n"), {})

    def test_mount_unescape(self):
        mounts = parse_mounts("UUID=abc /var/lib/my\\040data xfs rw,relatime 0 0\n")
        self.assertEqual(mounts[0][1], "/var/lib/my data")
        self.assertEqual(mounts[0][2], "xfs")


class NetworkParserTests(unittest.TestCase):
    def test_net_dev(self):
        text = (
            "Inter-|   Receive                                                |  Transmit\n"
            " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
            "    lo: 1000 10 0 0 0 0 0 0 2000 20 0 0 0 0 0 0\n"
            "  eth0: 5000 50 1 2 0 0 0 0 6000 60 3 4 0 0 0 0\n"
        )
        parsed = parse_net_dev(text)
        self.assertEqual(parsed["eth0"]["rx_bytes"], 5000)
        self.assertEqual(parsed["eth0"]["tx_bytes"], 6000)
        self.assertEqual(parsed["eth0"]["rx_err"], 1)
        self.assertEqual(parsed["eth0"]["tx_drop"], 4)
        self.assertEqual(parsed["lo"]["rx_packets"], 10)

    def test_tcp_states(self):
        text = (
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 1\n"
            "   1: 0100007F:1F90 0100007F:8000 01 00000000:00000000 00:00000000 00000000  1000        0 2\n"
            "   2: 0100007F:1F90 0100007F:8001 06 00000000:00000000 00:00000000 00000000  1000        0 3\n"
        )
        counts = parse_tcp_counts(text)
        self.assertEqual(counts.listen, 1)
        self.assertEqual(counts.established, 1)
        self.assertEqual(counts.time_wait, 1)
        self.assertEqual(counts.total, 3)


class ProcessParserTests(unittest.TestCase):
    def test_proc_stat(self):
        fields = " ".join(str(i) for i in range(1, 26))
        line = "1234 (my worker (1)) S %s\n" % fields
        parsed = parse_proc_stat(line)
        self.assertIsNotNone(parsed)
        pid, comm, state, utime, stime, threads, starttime = parsed
        self.assertEqual(pid, 1234)
        self.assertEqual(comm, "my worker (1)")
        self.assertEqual(state, "S")
        self.assertEqual(utime, 11)
        self.assertEqual(stime, 12)
        self.assertEqual(threads, 17)
        self.assertEqual(starttime, 19)

    def test_proc_stat_malformed(self):
        self.assertIsNone(parse_proc_stat("garbage"))
        self.assertIsNone(parse_proc_stat("12 (x) S"))

    def test_statm(self):
        self.assertEqual(parse_statm("100 42 10 5 0 0 0"), 42)
        self.assertEqual(parse_statm("bad"), 0)


class ServiceParserTests(unittest.TestCase):
    def test_failed_units(self):
        text = (
            "\u25cf backup.service loaded failed failed Nightly backup\n"
            "  tailscaled.service loaded failed failed Tailscale\n"
            "\u25cf session-c24.scope loaded failed failed Session c24\n"
            "  run-user-0.mount loaded failed failed /run/user/0\n"
        )
        self.assertEqual(parse_failed_units(text), ["backup.service", "tailscaled.service"])

    def test_show_output(self):
        values = parse_show_output("LoadState=loaded\nActiveState=active\nSubState=running\n")
        self.assertEqual(values["ActiveState"], "active")

    def test_timers(self):
        text = "Fri 2026-12-11 15:00:00 UTC  2h 10min left  Thu 2026-12-10 15:00:00 UTC  22h ago backup.timer backup.service\n"
        timers = parse_timers(text)
        self.assertEqual(timers[0][0], "backup.timer")
        self.assertIn("2026-12-11", timers[0][1])


class UpdateParserTests(unittest.TestCase):
    def test_check_update(self):
        text = (
            "Last metadata expiration check: 0:10:00 ago.\n"
            "kernel.x86_64        5.14.0-427.13.1.el9_4    baseos\n"
            "openssl-libs.x86_64  1:3.0.7-27.el9             baseos\n"
            "\n"
            "Obsoleting Packages\n"
        )
        self.assertEqual(parse_check_update(text), 2)

    def test_updateinfo(self):
        text = (
            "Last metadata expiration check: 0:01:00 ago.\n"
            "RHSA-2026:1234 Important/Sec. kernel.x86_64 5.14.0-427.13.1.el9_4\n"
        )
        self.assertEqual(parse_updateinfo(text), 1)


class JournalParserTests(unittest.TestCase):
    def test_skip_boot_header(self):
        text = (
            "-- Logs begin at Thu 2026-12-10 00:00:00 UTC, end at Fri 2026-12-11 00:00:00 UTC. --\n"
            "2026-12-11T10:00:00+0000 host sshd[1]: Accepted publickey for root\n"
            "\n"
        )
        lines = parse_journal_output(text)
        self.assertEqual(len(lines), 1)
        self.assertIn("Accepted publickey", lines[0])


if __name__ == "__main__":
    unittest.main()
