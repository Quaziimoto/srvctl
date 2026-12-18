"""Render every panel's content without curses, covering populated states."""

import unittest

from srvctl.config import AppConfig
from srvctl.model import (
    AIModel,
    AIReport,
    MountUsage,
    ProcInfo,
    RaidArray,
    SensorReport,
    SlowReport,
    Snapshot,
    TempReading,
    Workload,
    WorkloadReport,
)
from srvctl.tui import TITLES, Dashboard, compute_layout


def _snapshot(loaded=True):
    snap = Snapshot(timestamp=1.0)
    snap.cpu.total = 42.0
    snap.cpu.per_core = [10.0, 90.0, 30.0, 0.0]
    snap.mem.total = 64 << 30
    snap.mem.used = 20 << 30
    snap.mem.cached = 30 << 30
    snap.mounts = [MountUsage(mount="/", total=100 << 30, used=50 << 30, pct=50.0)]
    snap.procs = [ProcInfo(pid=1, name="llama-server", user="ollama", cpu=95.0, rss=9 << 30, cmd="llama-server")]
    snap.workloads = WorkloadReport(
        vms=[Workload(kind="vm", name="web01", pid=10, cpu=12.0, rss=4 << 30)],
        ai=[Workload(kind="ai", name="llama.cpp", pid=11, cpu=95.0, rss=9 << 30, detail="Qwen4-35B")],
        virt_services=["libvirtd"],
        containers=2,
    )
    snap.sensors = SensorReport(
        temps=[TempReading("CPU0 Core 0", 45.0), TempReading("CPU1 Core 0", 72.0)],
        max_temp=72.0,
        avg_temp=58.5,
    )
    snap.raid = [RaidArray(name="md0", level="raid0", state="active", devices=6, size=6 << 40)]
    models = [
        AIModel(name="hf.co/Org/Qwen4-35B-A3B-GGUF:Q4_K_M", size="36 GB", params="35B", quant="Q4_K_M"),
        AIModel(name="llama3.2:latest", size="2.0 GB", params="3.2B"),
    ]
    snap.ai = AIReport(
        available=True,
        version="0.40.21",
        models=models,
        loaded=[
            AIModel(
                name=models[0].name, size="34 GB", loaded=True, processor="100% CPU",
                until="18:40", family="qwen4exp", params="35B", quant="Q4_K_M", context=4096,
            )
        ] if loaded else [],
    )
    snap.slow = SlowReport()
    return snap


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

    def test_with_loaded_model_vm_and_ai_process(self):
        self._render_all(_snapshot(loaded=True))

    def test_with_idle_models(self):
        self._render_all(_snapshot(loaded=False))

    def test_empty_snapshot(self):
        self._render_all(Snapshot(timestamp=1.0))

    def test_loaded_model_art_matches_family(self):
        self.dash.snapshot = _snapshot(loaded=True)
        art, tag = self.dash._ai_art()
        self.assertEqual(tag, "ai")
        self.assertTrue(any("Qwen4-35B" in line for line in art))
        self.assertTrue(any("/ ____ \\" in line for line in art))  # the Qwen art

    def test_every_panel_has_a_title(self):
        for name in ("cpu", "memory", "workloads", "sensors", "history", "journal"):
            self.assertIn(name, TITLES)


if __name__ == "__main__":
    unittest.main()
