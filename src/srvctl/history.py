"""Small on-disk history of usage samples, for fill prediction and SMART trends."""

from __future__ import annotations

import json
import os
from typing import List, Optional

HISTORY_PATH = "/var/lib/srvctl/history.jsonl"
DAY = 86400.0
ROTATE_BYTES = 1 << 20
WINDOW_DAYS = 14


def load_samples(path: str = HISTORY_PATH) -> List[dict]:
    samples = []
    try:
        with open(path) as fh:
            for line in fh:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and "t" in item:
                    samples.append(item)
    except OSError:
        return []
    return samples


def append_sample(path: str, sample: dict, now: float, keep_days: float = 90) -> None:
    record = dict(sample)
    record["t"] = now
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > ROTATE_BYTES:
            kept = [s for s in load_samples(path) if s["t"] >= now - keep_days * DAY]
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                for item in kept:
                    fh.write(json.dumps(item) + "\n")
            os.replace(tmp, path)
        with open(path, "a") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass  # history is best-effort; never break a check run


def predict_full_days(samples: List[dict], mount: str) -> Optional[float]:
    points = [(s["t"], s["fs"][mount], s.get("fs_total", {}).get(mount))
              for s in samples if mount in s.get("fs", {})]
    if len(points) < 2:
        return None
    latest_t = points[-1][0]
    points = [p for p in points if p[0] >= latest_t - WINDOW_DAYS * DAY]
    if len(points) < 2 or points[-1][0] - points[0][0] < DAY:
        return None
    n = float(len(points))
    mean_t = sum(p[0] for p in points) / n
    mean_u = sum(p[1] for p in points) / n
    var = sum((p[0] - mean_t) ** 2 for p in points)
    if var == 0:
        return None
    slope = sum((p[0] - mean_t) * (p[1] - mean_u) for p in points) / var  # bytes per second
    total = points[-1][2]
    if slope <= 0 or not total:
        return None
    free = total - points[-1][1]
    return max(0.0, free / slope / DAY)


def smart_growing(samples: List[dict], dev: str, attr: str) -> bool:
    values = [s["smart"][dev][attr] for s in samples
              if dev in s.get("smart", {}) and s["smart"][dev].get(attr) is not None]
    return len(values) >= 2 and values[-1] > values[0]


def sample_from_snapshot(snapshot) -> dict:
    sample = {
        "fs": {m.mount: m.used for m in snapshot.mounts},
        "fs_total": {m.mount: m.total for m in snapshot.mounts},
    }
    if snapshot.slow is not None:
        sample["smart"] = {
            r.device: {"reallocated": r.reallocated, "pending": r.pending, "uncorrectable": r.uncorrectable}
            for r in snapshot.slow.smart if r.available
        }
    return sample
