import unittest

from srvctl.art import MODEL_ART, graph, model_family, with_caption
from srvctl.collectors.ai import parse_api_ps, parse_api_tags, parse_ollama_list
from srvctl.collectors.raid import parse_mdstat
from srvctl.tui import compute_layout

MDSTAT = """Personalities : [raid0]
md0 : active raid0 sdg[5] sdf[4] sde[3] sdd[2] sdc[1] sdb[0]
      5859781632 blocks super 1.2 512k chunks

unused devices: <none>
"""


class ArtTests(unittest.TestCase):
    def test_model_family(self):
        self.assertEqual(model_family("hf.co/x/Qwen4-35B-A3B-GGUF:Q4_K_M"), "qwen")
        self.assertEqual(model_family("deepseek-r1:8b", "llama"), "deepseek")
        self.assertEqual(model_family("llama3.2:3b"), "llama")
        self.assertEqual(model_family("gemma3:4b"), "gemma")
        self.assertEqual(model_family("mixtral:8x7b"), "mistral")
        self.assertEqual(model_family("inkling-2-mini", ""), "robot")
        self.assertEqual(model_family("custom", "qwen3moe"), "qwen")

    def test_art_is_ascii_and_small(self):
        for key, art in MODEL_ART.items():
            for line in art:
                line.encode("ascii")
                self.assertLessEqual(len(line), 16, key)
            self.assertLessEqual(len(art), 7, key)

    def test_caption_is_padded(self):
        lines = with_caption(MODEL_ART["llama"], ["llama3.2", "3B Q4_K_M"])
        self.assertEqual(len(lines), len(MODEL_ART["llama"]) + 2)
        self.assertEqual(len({len(line) for line in lines}), 1)

    def test_graph_shape(self):
        rows = graph([0, 50, 100], 10, 4)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(len(row) == 10 for row in rows))
        self.assertEqual(rows[0][-1], "█")  # 100% reaches the top row
        self.assertEqual(rows[0][-3], " ")
        ascii_rows = graph([25, 75], 5, 2, utf8=False)
        for row in ascii_rows:
            row.encode("ascii")


class AIParseTests(unittest.TestCase):
    def test_api_tags_and_ps(self):
        tags = {"models": [{"name": "qwen3:4b", "size": 2_500_000_000,
                            "details": {"family": "qwen3", "parameter_size": "4.0B",
                                        "quantization_level": "Q4_K_M"}}]}
        models = parse_api_tags(tags)
        self.assertEqual(models[0].name, "qwen3:4b")
        self.assertEqual(models[0].size, "2.5 GB")
        self.assertEqual(models[0].params, "4.0B")
        ps = {"models": [{"name": "qwen3:4b", "size": 4_000_000_000, "size_vram": 0,
                          "expires_at": "2026-12-11T16:40:00-05:00", "context_length": 4096}]}
        loaded = parse_api_ps(ps)
        self.assertTrue(loaded[0].loaded)
        self.assertEqual(loaded[0].processor, "100% CPU")
        self.assertEqual(loaded[0].until, "16:40")
        self.assertEqual(loaded[0].context, 4096)

    def test_cli_list(self):
        text = ("NAME             ID              SIZE      MODIFIED\n"
                "llama3.2:latest  a80c4f17acd5    2.0 GB    3 weeks ago\n")
        models = parse_ollama_list(text)
        self.assertEqual([(m.name, m.size) for m in models], [("llama3.2:latest", "2.0 GB")])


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
