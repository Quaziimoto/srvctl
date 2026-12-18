"""Network interface throughput and TCP socket state counts."""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from ..model import IfaceStats, TcpCounts
from ..util import safe_read

TCP_STATES = {
    "01": "ESTABLISHED",
    "02": "SYN_SENT",
    "03": "SYN_RECV",
    "04": "FIN_WAIT1",
    "05": "FIN_WAIT2",
    "06": "TIME_WAIT",
    "07": "CLOSE",
    "08": "CLOSE_WAIT",
    "09": "LAST_ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
}


def parse_net_dev(text: str) -> Dict[str, Dict[str, int]]:
    """Parse /proc/net/dev into per-interface counters."""
    result: Dict[str, Dict[str, int]] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, raw = line.split(":", 1)
        name = name.strip()
        if not name or name == "Inter-|":
            continue
        values = raw.split()
        if len(values) < 16:
            continue
        try:
            numbers = [int(item) for item in values[:16]]
        except ValueError:
            continue
        result[name] = {
            "rx_bytes": numbers[0],
            "rx_packets": numbers[1],
            "rx_err": numbers[2],
            "rx_drop": numbers[3],
            "tx_bytes": numbers[8],
            "tx_packets": numbers[9],
            "tx_err": numbers[10],
            "tx_drop": numbers[11],
        }
    return result


def parse_tcp_counts(text: str) -> TcpCounts:
    """Count sockets by state from /proc/net/tcp or tcp6."""
    counts = TcpCounts()
    states: Dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] == "sl":
            continue
        state = parts[3].upper()
        states[state] = states.get(state, 0) + 1
    counts.established = states.get("01", 0)
    counts.time_wait = states.get("06", 0)
    counts.close_wait = states.get("08", 0)
    counts.listen = states.get("0A", 0)
    counts.total = sum(states.values())
    counts.other = counts.total - (
        counts.established + counts.time_wait + counts.close_wait + counts.listen
    )
    return counts


def _merge_tcp(first: TcpCounts, second: TcpCounts) -> TcpCounts:
    return TcpCounts(
        established=first.established + second.established,
        time_wait=first.time_wait + second.time_wait,
        close_wait=first.close_wait + second.close_wait,
        listen=first.listen + second.listen,
        other=first.other + second.other,
        total=first.total + second.total,
    )


def _interface_state(name: str) -> str:
    text = safe_read("/sys/class/net/%s/operstate" % name).strip()
    return text or "unknown"


class NetSampler:
    def __init__(self) -> None:
        self._previous: Dict[str, Dict[str, int]] = {}
        self._previous_at: Optional[float] = None

    def sample(self) -> Tuple[List[IfaceStats], TcpCounts]:
        now = time.monotonic()
        current = parse_net_dev(safe_read("/proc/net/dev"))
        elapsed = (now - self._previous_at) if self._previous_at else 0.0
        interfaces: List[IfaceStats] = []
        for name, counters in current.items():
            previous = self._previous.get(name)
            rx_bps = tx_bps = 0.0
            if previous and elapsed > 0:
                rx_bps = max(0, counters["rx_bytes"] - previous["rx_bytes"]) / elapsed
                tx_bps = max(0, counters["tx_bytes"] - previous["tx_bytes"]) / elapsed
            interfaces.append(
                IfaceStats(
                    name=name,
                    state=_interface_state(name),
                    rx_bps=rx_bps,
                    tx_bps=tx_bps,
                    rx_err=counters["rx_err"],
                    tx_err=counters["tx_err"],
                    rx_drop=counters["rx_drop"],
                    tx_drop=counters["tx_drop"],
                )
            )
        # Real interfaces first, loopback last, then alphabetical.
        interfaces.sort(key=lambda item: (item.name == "lo", item.name))
        self._previous = current
        self._previous_at = now

        tcp = parse_tcp_counts(safe_read("/proc/net/tcp"))
        tcp6 = parse_tcp_counts(safe_read("/proc/net/tcp6"))
        return interfaces, _merge_tcp(tcp, tcp6)
