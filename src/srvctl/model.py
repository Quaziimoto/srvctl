"""Dataclasses describing a point-in-time snapshot of a server."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class SystemInfo:
    hostname: str = ""
    os_name: str = ""
    kernel: str = ""
    uptime: float = 0.0
    boot_time: float = 0.0
    load1: float = 0.0
    load5: float = 0.0
    load15: float = 0.0
    cpu_count: int = 1
    cpu_model: str = ""
    sockets: int = 0
    cores: int = 0
    threads: int = 0
    virtualization: str = ""
    users: List[str] = field(default_factory=list)
    chrony: str = "n/a"
    fd_used: int = 0
    fd_max: int = 0


@dataclass
class CpuInfo:
    total: float = 0.0
    per_core: List[float] = field(default_factory=list)
    freq_mhz: Optional[float] = None
    psi: Optional[float] = None
    procs_running: int = 0
    procs_total: int = 0


@dataclass
class MemInfo:
    total: int = 0
    used: int = 0
    available: int = 0
    buffers: int = 0
    cached: int = 0
    dirty: int = 0
    swap_total: int = 0
    swap_used: int = 0
    swap_in: float = 0.0
    swap_out: float = 0.0
    psi: Optional[float] = None
    psi_io: Optional[float] = None


@dataclass
class MountUsage:
    mount: str = ""
    fstype: str = ""
    total: int = 0
    used: int = 0
    free: int = 0
    pct: float = 0.0
    inode_pct: Optional[float] = None
    ro: bool = False


@dataclass
class DiskIO:
    device: str = ""
    read_bps: float = 0.0
    write_bps: float = 0.0
    read_iops: float = 0.0
    write_iops: float = 0.0
    util: float = 0.0


@dataclass
class IfaceStats:
    name: str = ""
    state: str = ""
    rx_bps: float = 0.0
    tx_bps: float = 0.0
    rx_err: int = 0
    tx_err: int = 0
    rx_drop: int = 0
    tx_drop: int = 0


@dataclass
class TcpCounts:
    established: int = 0
    time_wait: int = 0
    close_wait: int = 0
    listen: int = 0
    other: int = 0
    total: int = 0


@dataclass
class ProcInfo:
    pid: int = 0
    name: str = ""
    user: str = ""
    state: str = "?"
    cpu: float = 0.0
    mem: float = 0.0
    rss: int = 0
    threads: int = 0
    cpu_time: float = 0.0
    cmd: str = ""


@dataclass
class Workload:
    """A virtual machine or AI runtime discovered from the process table."""

    kind: str = ""  # "vm" or "ai"
    name: str = ""
    pid: int = 0
    cpu: float = 0.0
    mem: float = 0.0
    rss: int = 0
    detail: str = ""


@dataclass
class WorkloadReport:
    vms: List[Workload] = field(default_factory=list)
    ai: List[Workload] = field(default_factory=list)
    virt_services: List[str] = field(default_factory=list)
    containers: int = 0


@dataclass
class TempReading:
    label: str = ""
    celsius: float = 0.0


@dataclass
class SensorReport:
    temps: List[TempReading] = field(default_factory=list)
    max_temp: Optional[float] = None
    avg_temp: Optional[float] = None


@dataclass
class AIModel:
    name: str = ""
    size: str = ""
    loaded: bool = False
    processor: str = ""
    until: str = ""
    family: str = ""
    params: str = ""
    quant: str = ""
    context: int = 0


@dataclass
class AIReport:
    available: bool = False
    models: List[AIModel] = field(default_factory=list)
    loaded: List[AIModel] = field(default_factory=list)
    version: str = ""
    error: str = ""


@dataclass
class RaidArray:
    name: str = ""
    level: str = ""
    state: str = ""
    devices: int = 0
    size: int = 0
    members: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    spares: List[str] = field(default_factory=list)
    bitmap: str = ""
    degraded: bool = False
    sync_action: str = "idle"
    progress: Optional[float] = None
    eta: str = ""
    mismatch_cnt: Optional[int] = None
    uuid: str = ""


@dataclass
class ServiceEntry:
    name: str = ""
    load_state: str = ""
    active: str = ""
    sub: str = ""


@dataclass
class ServiceReport:
    available: bool = False
    failed: List[str] = field(default_factory=list)
    watched: List[ServiceEntry] = field(default_factory=list)
    timers: List[Tuple[str, str]] = field(default_factory=list)


@dataclass
class JournalReport:
    available: bool = False
    lines: List[str] = field(default_factory=list)
    failed_ssh: Optional[int] = None
    oom: Optional[int] = None
    window: str = "1h"


@dataclass
class UpdateReport:
    available: bool = False
    updates: Optional[int] = None
    security: Optional[int] = None
    reboot_required: Optional[bool] = None
    restart_services: Optional[int] = None
    detail: str = ""


@dataclass
class SecurityReport:
    selinux: str = "unavailable"
    firewall: str = "unknown"
    failed_ssh: Optional[int] = None
    users: List[str] = field(default_factory=list)
    listening: int = 0
    failed_units: int = 0


@dataclass
class SlowReport:
    services: ServiceReport = field(default_factory=ServiceReport)
    journal: JournalReport = field(default_factory=JournalReport)
    updates: UpdateReport = field(default_factory=UpdateReport)
    security: SecurityReport = field(default_factory=SecurityReport)
    chrony: str = "n/a"
    collected_at: float = 0.0
    error: str = ""


@dataclass
class Snapshot:
    timestamp: float = 0.0
    system: SystemInfo = field(default_factory=SystemInfo)
    cpu: CpuInfo = field(default_factory=CpuInfo)
    mem: MemInfo = field(default_factory=MemInfo)
    mounts: List[MountUsage] = field(default_factory=list)
    diskio: List[DiskIO] = field(default_factory=list)
    ifaces: List[IfaceStats] = field(default_factory=list)
    tcp: TcpCounts = field(default_factory=TcpCounts)
    procs: List[ProcInfo] = field(default_factory=list)
    proc_counts: Dict[str, int] = field(default_factory=dict)
    workloads: WorkloadReport = field(default_factory=WorkloadReport)
    sensors: SensorReport = field(default_factory=SensorReport)
    raid: List[RaidArray] = field(default_factory=list)
    ai: AIReport = field(default_factory=AIReport)
    slow: Optional[SlowReport] = None


@dataclass
class Alert:
    level: str  # "WARN" or "CRIT"
    source: str
    message: str
