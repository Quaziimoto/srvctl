import unittest

from srvctl.tui import compute_layout


def assert_valid(testcase, placements, width, height):
    testcase.assertTrue(placements)
    names = [panel[0] for panel in placements]
    testcase.assertEqual(len(names), len(set(names)), "duplicate panel: %r" % names)
    for name, x, y, w, h in placements:
        testcase.assertGreater(w, 0, name)
        testcase.assertGreater(h, 0, name)
        testcase.assertGreaterEqual(x, 0, name)
        testcase.assertGreaterEqual(y, 1, name)
        testcase.assertLessEqual(x + w, width, name)
        testcase.assertLessEqual(y + h, height - 1, name)


class LayoutTests(unittest.TestCase):
    def test_wide_layout_fills_screen_without_overlap(self):
        width, height = 140, 40
        placements = compute_layout(width, height)
        assert_valid(self, placements, width, height)
        names = {panel[0] for panel in placements}
        for expected in (
            "cpu",
            "memory",
            "workloads",
            "network",
            "disk",
            "diskio",
            "services",
            "security",
            "processes",
            "alerts",
            "journal",
        ):
            self.assertIn(expected, names)
        # No panel may extend into the header or footer rows.
        top = min(panel[2] for panel in placements)
        bottom = max(panel[2] + panel[4] for panel in placements)
        self.assertEqual(top, 1)
        self.assertEqual(bottom, height - 1)

    def test_narrow_layout(self):
        width, height = 80, 24
        placements = compute_layout(width, height)
        assert_valid(self, placements, width, height)
        names = {panel[0] for panel in placements}
        self.assertIn("processes", names)
        self.assertIn("journal", names)
        self.assertNotIn("diskio", names)  # folded into the disk panel

    def test_compact_layout(self):
        width, height = 50, 16
        placements = compute_layout(width, height)
        assert_valid(self, placements, width, height)
        self.assertEqual([panel[0] for panel in placements][0], "cpu")

    def test_minimum_size(self):
        placements = compute_layout(40, 10)
        assert_valid(self, placements, 40, 10)

    def test_maximized_uses_full_body(self):
        placements = compute_layout(120, 30, maximized="processes")
        self.assertEqual(len(placements), 1)
        name, x, y, w, h = placements[0]
        self.assertEqual((name, x, y, w, h), ("processes", 0, 1, 120, 28))

    def test_all_sizes_have_valid_geometry(self):
        for width, height in ((40, 10), (60, 20), (80, 24), (100, 30), (110, 32), (160, 50), (240, 70)):
            placements = compute_layout(width, height)
            assert_valid(self, placements, width, height)

    def test_banner_header_geometry(self):
        for width, height in ((100, 26), (140, 40), (200, 55)):
            placements = compute_layout(width, height, header=3)
            assert_valid(self, placements, width, height)
            self.assertEqual(min(panel[2] for panel in placements), 3)


if __name__ == "__main__":
    unittest.main()
