"""Read temperature sensors from Linux hwmon (no lm-sensors dependency)."""

from __future__ import annotations

import glob
import os
import re
from collections import Counter
from typing import List, Tuple

from ..model import SensorReport, TempReading
from ..util import safe_read

_CPU_SENSORS = {"coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"}
_TEMP_RE = re.compile(r"temp(\d+)_input$")


def _device_list() -> List[Tuple[str, str]]:
    devices: List[Tuple[str, str]] = []
    for path in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        name = safe_read(os.path.join(path, "name")).strip() or os.path.basename(path)
        devices.append((path, name))
    return devices


def _temp_inputs(path: str) -> List[str]:
    def key(item: str) -> int:
        match = _TEMP_RE.search(item)
        return int(match.group(1)) if match else 0

    return sorted(glob.glob(os.path.join(path, "temp*_input")), key=key)


def read_sensors() -> SensorReport:
    devices = _device_list()
    totals = Counter(name for _, name in devices)
    seen = Counter()
    readings: List[TempReading] = []

    for path, name in devices:
        index = seen[name]
        seen[name] += 1
        prefix = ""
        if totals[name] > 1 and name in _CPU_SENSORS:
            prefix = "CPU%d " % index
        elif name not in _CPU_SENSORS:
            prefix = name + " "
        for input_path in _temp_inputs(path):
            try:
                celsius = int(safe_read(input_path).strip()) / 1000.0
            except ValueError:
                continue
            if celsius <= 0 or celsius > 150:
                continue
            label = safe_read(input_path[:-6] + "_label").strip()
            if not label:
                label = os.path.basename(input_path).replace("_input", "")
            readings.append(
                TempReading(label=(prefix + label).strip(), celsius=round(celsius, 1))
            )

    report = SensorReport(temps=readings)
    if readings:
        values = [item.celsius for item in readings]
        report.max_temp = max(values)
        report.avg_temp = sum(values) / len(values)
    return report
