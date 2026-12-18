"""Static and dynamic host identity, load and time-sync information."""

from __future__ import annotations

import os
import platform
import pwd
import socket
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from ..model import SystemInfo
from ..util import have, run_cmd, safe_read


@dataclass
class StaticSystem:
    hostname: str
    os_name: str
    kernel: str
    cpu_count: int
    cpu_model: str
    sockets: int
    cores: int
    threads: int
    virtualization: str


def _os_name() -> str:
    redhat = safe_read("/etc/redhat-release").strip()
    if redhat:
        return redhat
    for line in safe_read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return "Linux"


def _virtualization() -> str:
    if have("systemd-detect-virt"):
        rc, out, _ = run_cmd(["systemd-detect-virt"], timeout=2)
        if rc == 0 and out.strip() and out.strip() != "none":
            return out.strip()
        if rc == 1:
            return "bare metal"
    return "unknown"


def _clean_model(text: str) -> str:
    for token in ("(R)", "(TM)", "(r)", "(tm)"):
        text = text.replace(token, "")
    return " ".join(text.split())


def _cpu_topology(cpu_count: int) -> Tuple[str, int, int, int]:
    """Return (model, sockets, physical cores, threads) using lscpu."""
    model = ""
    sockets = 0
    cores_per_socket = 0
    threads = cpu_count
    rc, out, _ = run_cmd(["lscpu"], timeout=2)
    if rc == 0:
        for line in out.splitlines():
            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()
            if key == "model name" and value:
                model = _clean_model(value)
            elif key in ("socket(s)", "sockets"):
                try:
                    sockets = int(value)
                except ValueError:
                    pass
            elif key.startswith("core(s) per socket"):
                try:
                    cores_per_socket = int(value)
                except ValueError:
                    pass
            elif key == "thread(s) per core":
                try:
                    per_core = int(value)
                    if not sockets:
                        threads = cpu_count
                    elif cores_per_socket:
                        threads = sockets * cores_per_socket * per_core
                except ValueError:
                    pass
    if not model:
        for line in safe_read("/proc/cpuinfo").splitlines():
            if line.lower().startswith("model name"):
                model = _clean_model(line.split(":", 1)[1])
                break
    if not sockets:
        sockets = 1
    if not cores_per_socket:
        cores_per_socket = max(1, threads // max(1, sockets * 2))
    cores = max(1, sockets * cores_per_socket)
    threads = max(cores, threads)
    return model or "CPU", sockets, cores, threads


def static_system() -> StaticSystem:
    uname = platform.uname()
    cpu_count = max(1, os.cpu_count() or 1)
    model, sockets, cores, threads = _cpu_topology(cpu_count)
    return StaticSystem(
        hostname=socket.gethostname(),
        os_name=_os_name(),
        kernel=uname.release,
        cpu_count=cpu_count,
        cpu_model=model,
        sockets=sockets,
        cores=cores,
        threads=threads,
        virtualization=_virtualization(),
    )


def _read_uptime() -> float:
    text = safe_read("/proc/uptime")
    try:
        return float(text.split()[0])
    except (IndexError, ValueError):
        return 0.0


def _read_load() -> Tuple[float, float, float]:
    try:
        return os.getloadavg()
    except (AttributeError, OSError):
        text = safe_read("/proc/loadavg").split()
        try:
            return float(text[0]), float(text[1]), float(text[2])
        except (IndexError, ValueError):
            return 0.0, 0.0, 0.0


def _logged_in_users() -> List[str]:
    users: List[str] = []
    rc, out, _ = run_cmd(["who"], timeout=2)
    if rc == 0:
        for line in out.splitlines():
            parts = line.split()
            if parts:
                users.append(parts[0])
    else:
        try:
            users.append(pwd.getpwuid(os.getuid()).pw_name)
        except KeyError:
            users.append(str(os.getuid()))
    # De-duplicate while preserving order.
    seen = set()
    result = []
    for user in users:
        if user not in seen:
            seen.add(user)
            result.append(user)
    return result


def chrony_status() -> str:
    """Return a short chrony/ntp sync description."""
    if have("chronyc"):
        rc, out, _ = run_cmd(["chronyc", "-n", "tracking"], timeout=2)
        if rc == 0:
            leap = ""
            offset = ""
            for line in out.splitlines():
                if line.lower().startswith("leap status"):
                    leap = line.split(":", 1)[1].strip()
                elif line.lower().startswith("system time"):
                    offset = line.split(":", 1)[1].strip().split()[0]
            if leap:
                synced = leap.lower().startswith("normal")
                label = "synced" if synced else leap.lower()
                if offset:
                    return "%s (%s)" % (label, offset)
                return label
    if have("timedatectl"):
        rc, out, _ = run_cmd(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], timeout=2)
        if rc == 0 and out.strip():
            return "synced" if out.strip() == "yes" else "unsynced"
    return "n/a"


def _file_descriptors() -> Tuple[int, int]:
    """Return (allocated, max) file handles from /proc/sys/fs/file-nr."""
    parts = safe_read("/proc/sys/fs/file-nr").split()
    if len(parts) >= 3:
        try:
            return int(parts[0]), int(parts[2])
        except ValueError:
            pass
    return 0, 0


def dynamic_system(static: StaticSystem) -> SystemInfo:
    uptime = _read_uptime()
    load1, load5, load15 = _read_load()
    fd_used, fd_max = _file_descriptors()
    return SystemInfo(
        hostname=static.hostname,
        os_name=static.os_name,
        kernel=static.kernel,
        uptime=uptime,
        boot_time=time.time() - uptime,
        load1=load1,
        load5=load5,
        load15=load15,
        cpu_count=static.cpu_count,
        cpu_model=static.cpu_model,
        sockets=static.sockets,
        cores=static.cores,
        threads=static.threads,
        virtualization=static.virtualization,
        users=_logged_in_users(),
        chrony="n/a",
        fd_used=fd_used,
        fd_max=fd_max,
    )


def read_psi(path: str) -> Optional[float]:
    """Read the 60-second 'some' average from a /proc/pressure file."""
    text = safe_read(path)
    for line in text.splitlines():
        if line.startswith("some"):
            busy = 0.0
            for part in line.split()[1:]:
                if part.startswith("avg60="):
                    try:
                        busy = float(part.split("=", 1)[1])
                    except ValueError:
                        return None
            return busy
    return None
