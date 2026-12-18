import unittest

from srvctl.art import PANEL_ART, graph
from srvctl.collectors.raid import parse_mdstat
from srvctl.tui import compute_layout

MDSTAT = """Personalities : [raid0]
md0 : active raid0 sdg[5] sdf[4] sde[3] sdd[2] sdc[1] sdb[0]
      5859781632 blocks super 1.2 512k chunks

unused devices: <none>
"""


class ArtTests(unittest.TestCase):
    def test_art_is_ascii_and_small(self):
        for key, art in PANEL_ART.items():
            for line in art:
                line.encode("ascii")
                self.assertLessEqual(len(line), 16, key)
            self.assertLessEqual(len(art), 7, key)

    def test_graph_shape(self):
        rows = graph([0, 50, 100], 10, 4)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(len(row) == 10 for row in rows))
        self.assertEqual(rows[0][-1], "█")  # 100% reaches the top row
        self.assertEqual(rows[0][-3], " ")
        ascii_rows = graph([25, 75], 5, 2, utf8=False)
        for row in ascii_rows:
            row.encode("ascii")


class RaidTests(unittest.TestCase):
    def test_parse_mdstat(self):
        arrays = parse_mdstat(MDSTAT)
        self.assertEqual(len(arrays), 1)
        md = arrays[0]
        self.assertEqual((md.name, md.level, md.state, md.devices), ("md0", "raid0", "active", 6))
        self.assertEqual(md.size, 5859781632 * 1024)


class HistoryLayoutTests(unittest.TestCase):
    def test_tall_wide_layout_has_history_and_sensors(self):
        names = [p[0] for p in compute_layout(160, 45, header=3)]
        self.assertIn("history", names)
        self.assertIn("sensors", names)


if __name__ == "__main__":
    unittest.main()
