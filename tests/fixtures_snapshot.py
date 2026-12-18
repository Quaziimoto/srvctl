"""Shared populated Snapshot for content tests."""

from srvctl.model import (
    DiskError,
    KlogReport,
    PortageReport,
    ServiceEntry,
    ServiceReport,
    SmartReport,
    MountUsage,
    ProcInfo,
    RaidArray,
    SensorReport,
    SlowReport,
    Snapshot,
    TempReading,
)


def _snapshot(loaded=True):
    snap = Snapshot(timestamp=1.0)
    snap.cpu.total = 42.0
    snap.cpu.per_core = [10.0, 90.0, 30.0, 0.0]
    snap.mem.total = 64 << 30
    snap.mem.used = 20 << 30
    snap.mem.cached = 30 << 30
    snap.mounts = [MountUsage(mount="/", total=100 << 30, used=50 << 30, pct=50.0)]
    snap.procs = [ProcInfo(pid=1, name="llama-server", user="ollama", cpu=95.0, rss=9 << 30, cmd="llama-server")]
    snap.sensors = SensorReport(
        temps=[TempReading("CPU0 Core 0", 45.0), TempReading("CPU1 Core 0", 72.0)],
        max_temp=72.0,
        avg_temp=58.5,
    )
    snap.raid = [
        RaidArray(name="md0", level="raid1", state="active", size=1 << 40, members=["sdb"], failed=["sdc"],
                  bitmap="U_", degraded=True),
        RaidArray(name="md1", level="raid5", state="active", size=2 << 40, members=["sdd", "sde", "sdf"],
                  bitmap="UU_", degraded=True, sync_action="recover", progress=42.3, eta="12.5min"),
    ]
    if loaded:
        bad = ServiceEntry(name="sshd", runlevel="default", state="crashed")
        snap.slow = SlowReport(
            services=ServiceReport(available=True, entries=[bad], bad=[bad]),
            klog=KlogReport(available=True, source="dmesg",
                            errors=[DiskError("sdc", "2026-12-18T09:10:11", "I/O error, dev sdc")]),
            portage=PortageReport(sync_age_days=9.0, pending_updates=3, glsa=["202412-01"],
                                  cfg_updates=["/etc/ssh/sshd_config"], kernel_mismatch="running kernel x",
                                  notes=["n"]),
            smart=[SmartReport(device="sdb", available=True, passed=True, temp_c=35, reallocated=0, pending=0),
                   SmartReport(device="sdc", available=True, passed=False, temp_c=61, reallocated=8, pending=2),
                   SmartReport(device="sdd", note="needs root")],
        )
    else:
        snap.slow = SlowReport()
    return snap
