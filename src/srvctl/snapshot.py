"""Combine fast and slow collectors into snapshots for the UI and CLI."""

from __future__ import annotations

import threading
import time
from typing import List, Optional

from .config import AppConfig
from .collectors.ai import AICollector
from .collectors.cpu import CpuSampler
from .collectors.disk import DiskSampler
from .collectors.logs import LogCollector
from .collectors.memory import MemSampler
from .collectors.network import NetSampler
from .collectors.processes import ProcSampler
from .collectors.raid import read_raid
from .collectors.security import SecurityCollector
from .collectors.sensors import read_sensors
from .collectors.services import ServiceCollector
from .collectors.system import chrony_status, dynamic_system, static_system
from .collectors.updates import UpdateCollector
from .collectors.workloads import detect_workloads
from .model import SlowReport, Snapshot, UpdateReport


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
        self._services = ServiceCollector(cfg.watch)
        self._logs = LogCollector(cfg.log_window, cfg.log_priority, cfg.log_max_lines)
        self._updates = UpdateCollector(cfg.updates_enabled)
        self._security = SecurityCollector()
        self._ai = AICollector()
        self._last_users: List[str] = []
        self._last_listening = 0

    def fast(self) -> Snapshot:
        cpu = self._cpu.sample()
        mem = self._mem.sample()
        mounts, diskio = self._disk.sample()
        ifaces, tcp = self._net.sample()
        procs, counts = self._procs.sample(mem.total)
        workloads = detect_workloads(procs)
        sensors = read_sensors()
        raid = read_raid()
        ai = self._ai.collect()
        system = dynamic_system(self.static)
        self._last_users = system.users
        self._last_listening = tcp.listen
        return Snapshot(
            timestamp=time.time(),
            system=system,
            cpu=cpu,
            mem=mem,
            mounts=mounts,
            diskio=diskio,
            ifaces=ifaces,
            tcp=tcp,
            procs=procs,
            proc_counts=counts,
            workloads=workloads,
            sensors=sensors,
            raid=raid,
            ai=ai,
        )

    def slow(
        self,
        users: Optional[List[str]] = None,
        listening: Optional[int] = None,
        quick: bool = False,
    ) -> SlowReport:
        users = self._last_users if users is None else users
        listening = self._last_listening if listening is None else listening
        services = self._services.collect()
        journal = self._logs.collect()
        if quick:
            # First paint: skip the expensive dnf query unless it is cached.
            updates = self._updates.cached() or UpdateReport(detail="checking\u2026")
        else:
            updates = self._updates.collect()
        security = self._security.collect(
            journal,
            users,
            listening,
            len(services.failed),
        )
        return SlowReport(
            services=services,
            journal=journal,
            updates=updates,
            security=security,
            chrony=chrony_status(),
            collected_at=time.time(),
        )

    def collect(self, prime: bool = False) -> Snapshot:
        if prime:
            self.fast()
            time.sleep(0.25)
        snapshot = self.fast()
        snapshot.slow = self.slow(snapshot.system.users, snapshot.tcp.listen)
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
