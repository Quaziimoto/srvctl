"""Combine fast and slow collectors into snapshots for the UI and CLI."""

from __future__ import annotations

import os
import threading
import time
from typing import List, Optional

from .config import AppConfig
from .collectors.cpu import CpuSampler
from .collectors.disk import DiskSampler
from .collectors.klog import collect_klog
from .collectors.memory import MemSampler
from .collectors.network import NetSampler
from .collectors.openrc import collect_services
from .collectors.portage import PortageCollector
from .collectors.processes import ProcSampler
from .collectors.raid import read_raid
from .collectors.sensors import read_sensors
from .collectors.smart import read_smart
from .collectors.blockdev import LSBLK_ARGS, parse_lsblk
from .collectors.system import chrony_status, dynamic_system, static_system
from .model import SlowReport, Snapshot
from .util import run_cmd


def is_root() -> bool:
    return os.geteuid() == 0


class Snapshotter:
    """Owns samplers; fast metrics are cheap, slow metrics are cached."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.static = static_system()
        self._cpu = CpuSampler()
        self._mem = MemSampler()
        self._disk = DiskSampler()
        self._net = NetSampler()
        self._procs = ProcSampler()
        self._portage = PortageCollector()

    def fast(self) -> Snapshot:
        cpu = self._cpu.sample()
        mem = self._mem.sample()
        mounts, diskio = self._disk.sample()
        ifaces, tcp = self._net.sample()
        procs, counts = self._procs.sample(mem.total)
        return Snapshot(
            timestamp=time.time(),
            system=dynamic_system(self.static),
            cpu=cpu,
            mem=mem,
            mounts=mounts,
            diskio=diskio,
            ifaces=ifaces,
            tcp=tcp,
            procs=procs,
            proc_counts=counts,
            sensors=read_sensors(),
            raid=read_raid(root=is_root()),
        )

    def slow(self, quick: bool = False) -> SlowReport:
        rc, out, _ = run_cmd(LSBLK_ARGS)
        disks = [d.name for d in parse_lsblk(out if rc == 0 else "")]
        return SlowReport(
            services=collect_services(),
            klog=collect_klog(),
            portage=self._portage.collect(quick=quick),
            smart=read_smart(disks, root=is_root()),
            chrony=chrony_status(),
            collected_at=time.time(),
        )

    def collect(self, prime: bool = False) -> Snapshot:
        if prime:
            self.fast()
            time.sleep(0.25)
        snapshot = self.fast()
        snapshot.slow = self.slow()
        return snapshot


class SlowWorker(threading.Thread):
    """Refresh slow collectors off the UI thread so the TUI never blocks."""

    def __init__(self, snapshotter: Snapshotter, interval: float) -> None:
        super().__init__(daemon=True)
        self.snapshotter = snapshotter
        self.interval = max(5.0, interval)
        self._lock = threading.Lock()
        self._report: Optional[SlowReport] = None
        self._error = ""
        self._stop = threading.Event()
        self._kick = threading.Event()

    def run(self) -> None:
        try:
            report = self.snapshotter.slow(quick=True)
            with self._lock:
                self._report = report
        except Exception as exc:  # pragma: no cover - defensive
            with self._lock:
                self._error = str(exc)
        while not self._stop.is_set():
            try:
                report = self.snapshotter.slow()
                with self._lock:
                    self._report = report
                    self._error = ""
            except Exception as exc:  # keep the dashboard alive no matter what
                with self._lock:
                    self._error = str(exc)
            self._kick.wait(self.interval)
            self._kick.clear()

    def get(self) -> Optional[SlowReport]:
        with self._lock:
            return self._report

    def error(self) -> str:
        with self._lock:
            return self._error

    def kick(self) -> None:
        self._kick.set()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()
