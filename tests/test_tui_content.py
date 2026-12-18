"""Render every panel's content without curses, covering populated states."""

import unittest

from srvctl.config import AppConfig
from srvctl.model import MountUsage, Snapshot
from tests.fixtures_snapshot import _snapshot
from srvctl.tui import TITLES, Dashboard, compute_layout


class PanelContentTests(unittest.TestCase):
    def setUp(self):
        self.dash = Dashboard(AppConfig(), color=False)
        self.dash.utf8 = True

    def _render_all(self, snap):
        self.dash.snapshot = snap
        self.dash._record(snap)
        for width, height in ((80, 24), (100, 30), (140, 40), (160, 45), (240, 70)):
            placements = compute_layout(width, height, header=3)
            self.dash.names = [p[0] for p in placements]
            for name, _x, _y, w, h in placements:
                inner_w, inner_h = max(0, w - 2), max(0, h - 2)
                lines = self.dash._content(name, inner_w, inner_h, [])
                for line in lines:
                    self.assertIsInstance(line, tuple, name)
                    self.assertEqual(len(line), 2, name)
                    self.assertIsInstance(line[0], str, name)
                    self.assertIsInstance(line[1], str, name)
                self.dash._panel_art(name)
                self.dash._title(name)

    def test_populated(self):
        self._render_all(_snapshot(loaded=True))

    def test_slow_not_ready(self):
        self._render_all(_snapshot(loaded=False))

    def test_empty_snapshot(self):
        self._render_all(Snapshot(timestamp=1.0))

    def test_every_panel_has_a_title(self):
        for name in ("cpu", "memory", "raid", "gentoo", "services", "sensors", "history", "klog"):
            self.assertIn(name, TITLES)


if __name__ == "__main__":
    unittest.main()


class GentooPanelTests(unittest.TestCase):
    def setUp(self):
        self.dash = Dashboard(AppConfig(), color=False)
        self.dash.utf8 = True
        self.dash.snapshot = _snapshot(loaded=True)

    def test_raid_panel_degraded_red(self):
        lines = self.dash._raid_content(60, 20)
        self.assertTrue(lines[0][0].startswith("md0 raid1 active [U_]"))
        self.assertEqual(lines[0][1], "crit")
        self.assertIn(("  failed: sdc" in lines[1][0], lines[1][1]), [(True, "crit")])

    def test_raid_panel_rebuild_bar(self):
        lines = self.dash._raid_content(60, 20)
        rebuild = [l for l in lines if "recover" in l[0]]
        self.assertEqual(len(rebuild), 1)
        self.assertIn("42.3%", rebuild[0][0])
        self.assertIn("12.5min", rebuild[0][0])
        self.assertEqual(rebuild[0][1], "warn")

    def test_raid_panel_smart_rows(self):
        lines = dict((l[0].split()[0], l) for l in self.dash._raid_content(60, 20) if l[0].startswith("sd"))
        self.assertEqual(lines["sdb"][1], "ok")
        self.assertEqual(lines["sdc"][1], "crit")
        self.assertIn("needs root", lines["sdd"][0])

    def test_raid_panel_empty_hint(self):
        self.dash.snapshot = Snapshot(timestamp=1.0)
        self.assertEqual(self.dash._raid_content(60, 5)[0], ("no md arrays — srvctl raid create", "dim"))

    def test_gentoo_panel_lines(self):
        lines = self.dash._gentoo_content(60, 20)
        self.assertEqual(lines[0], ("sync  9.0 day(s) ago", "warn"))
        self.assertEqual(lines[1], ("@world updates  3", "warn"))
        self.assertEqual(lines[2], ("GLSA  202412-01", "warn"))
        self.assertEqual(lines[3], ("._cfg updates  1", "warn"))

    def test_alerts_use_history(self):
        day = 86400.0
        total = 1000 << 30
        self.dash.snapshot.mounts = [MountUsage(mount="/srv", total=total, used=500 << 30, pct=50.0)]
        self.dash.samples = [{"t": d * day, "fs": {"/srv": (980 - 100 + 20 * d) << 30}, "fs_total": {"/srv": total}}
                             for d in range(5)]
        alerts = self.dash._alerts()
        self.assertTrue(any(a.source == "full" and a.level == "CRIT" for a in alerts))

    def test_logo_says_srvctl(self):
        from srvctl.tui import LOGO, LOGO_WIDTH
        self.assertEqual(len(LOGO), 2)
        self.assertTrue(all(len(row) == LOGO_WIDTH for row in LOGO))
        self.assertEqual(LOGO[0].split(" ")[3:], ["\u2588\u2580\u2580", "\u2580\u2588\u2580", "\u2588\u2591\u2591"])
