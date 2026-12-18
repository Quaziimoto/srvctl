import os
import tempfile
import unittest

from srvctl.config import AppConfig, load_config, write_default_config


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = load_config("/nonexistent/srvctl.ini")
        self.assertEqual(cfg.refresh, 2.0)
        self.assertEqual(cfg.slow_refresh, 30.0)
        self.assertEqual(cfg.thresholds.disk_warn, 85.0)
        self.assertIn("sshd", cfg.watch)
        self.assertEqual(cfg.log_window, "1h")

    def test_file_overrides(self):
        text = (
            "[general]\n"
            "refresh = 5\n"
            "slow_refresh = 120\n"
            "[thresholds]\n"
            "disk_warn = 70\n"
            "disk_crit = 80\n"
            "load_warn_per_core = 2\n"
            "psi_io_warn = 30\n"
            "psi_mem_crit = 55\n"
            "watched_service_warn = false\n"
            "[services]\n"
            "watch = nginx, postgresql\n"
            "[processes]\n"
            "rows = 7\n"
            "[logs]\n"
            "window = 2h\n"
            "priority = warning\n"
            "max_lines = 50\n"
            "[updates]\n"
            "enabled = off\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.ini")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            cfg = load_config(path)
        self.assertEqual(cfg.refresh, 5.0)
        self.assertEqual(cfg.slow_refresh, 120.0)
        self.assertEqual(cfg.thresholds.disk_warn, 70.0)
        self.assertEqual(cfg.thresholds.disk_crit, 80.0)
        self.assertEqual(cfg.thresholds.load_warn_per_core, 2.0)
        self.assertEqual(cfg.thresholds.psi_io_warn, 30.0)
        self.assertEqual(cfg.thresholds.psi_mem_crit, 55.0)
        self.assertFalse(cfg.thresholds.watched_service_warn)
        self.assertEqual(cfg.watch, ["nginx", "postgresql"])
        self.assertEqual(cfg.process_rows, 7)
        self.assertEqual(cfg.log_window, "2h")
        self.assertEqual(cfg.log_priority, "warning")
        self.assertEqual(cfg.log_max_lines, 50)
        self.assertEqual(cfg.updates_enabled, "off")

    def test_invalid_numbers_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.ini")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[general]\nrefresh = not-a-number\n[thresholds]\ndisk_warn = nope\n")
            cfg = load_config(path)
        self.assertEqual(cfg.refresh, 2.0)
        self.assertEqual(cfg.thresholds.disk_warn, 85.0)

    def test_bounds_are_clamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.ini")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[general]\nrefresh = 0.01\nslow_refresh = 999999\n[logs]\nmax_lines = 99999\n")
            cfg = load_config(path)
        self.assertGreaterEqual(cfg.refresh, 0.5)
        self.assertLessEqual(cfg.slow_refresh, 3600.0)
        self.assertLessEqual(cfg.log_max_lines, 2000)

    def test_broken_file_returns_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.ini")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("this is not an ini file\n")
            cfg = load_config(path)
        self.assertEqual(cfg, AppConfig())

    def test_write_default_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "config.ini")
            write_default_config(path)
            self.assertTrue(os.path.isfile(path))
            cfg = load_config(path)
            self.assertEqual(cfg.thresholds.mem_crit, 95.0)
            self.assertEqual(cfg.watch, ["sshd", "chronyd", "firewalld"])


if __name__ == "__main__":
    unittest.main()
