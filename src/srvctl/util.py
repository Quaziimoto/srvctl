"""Small, dependency-free helpers shared by collectors, checks and UI code."""

from __future__ import annotations

import locale
import os
import shutil
import subprocess
from typing import List, Optional, Tuple


def safe_read(path: str, default: str = "") -> str:
    """Read a text file, returning *default* on any error."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return default


def run_cmd(args, timeout: float = 5.0, new_session: bool = False) -> Tuple[int, str, str]:
    """Run a command without a shell and capture output. ``new_session`` detaches it from
    the terminal, so Ctrl-C or a dropped SSH session doesn't kill it.

    Returns ``(returncode, stdout, stderr)``.  A missing binary yields
    ``(127, "", "not found")`` and a timeout yields ``(124, "", "timeout")``.
    """
    if isinstance(args, str):
        args = args.split()
    env = dict(os.environ)
    env.setdefault("LC_ALL", "C")
    env.setdefault("LANG", "C")
    try:
        proc = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            errors="replace",
            start_new_session=new_session,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", "not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:  # pragma: no cover - platform specific
        return 126, "", str(exc)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def human_bytes(value: float) -> str:
    """Format a byte count using binary units, e.g. ``1.4G``."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "?"
    if num < 0:
        num = 0.0
    if num < 1024:
        return "%dB" % int(num)
    units = ["K", "M", "G", "T", "P", "E"]
    idx = -1
    while num >= 1024 and idx < len(units) - 1:
        num /= 1024.0
        idx += 1
    if num < 10:
        return "%.1f%s" % (num, units[idx])
    return "%.0f%s" % (num, units[idx])


def human_rate(bytes_per_sec: float) -> str:
    return human_bytes(bytes_per_sec) + "/s"


def human_uptime(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return "%dd %dh" % (days, hours)
    if hours:
        return "%dh %dm" % (hours, minutes)
    return "%dm" % minutes


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


_BAR_CHARS: Optional[Tuple[str, str]] = None


def bar_chars() -> Tuple[str, str]:
    """Return (full, empty) characters suitable for the current locale."""
    global _BAR_CHARS
    if _BAR_CHARS is None:
        encoding = (locale.getpreferredencoding(False) or "").lower()
        if "utf" in encoding:
            _BAR_CHARS = ("\u2588", "\u2591")
        else:
            _BAR_CHARS = ("#", "-")
    return _BAR_CHARS


def make_bar(pct: float, width: int) -> str:
    width = max(1, int(width))
    pct = clamp(pct, 0.0, 100.0)
    full, empty = bar_chars()
    fill = int(round(pct / 100.0 * width))
    return full * fill + empty * (width - fill)


def split_columns(row: List[str], width: int, gap: int = 2) -> List[str]:
    """Pack fixed-width cells into lines.  Used for per-core CPU cells."""
    if not row:
        return []
    cell = max(len(item) for item in row) + gap
    per_line = max(1, width // cell)
    lines = []
    for start in range(0, len(row), per_line):
        lines.append("".join(item.ljust(cell) for item in row[start:start + per_line]).rstrip())
    return lines


def short(text: str, width: int) -> str:
    text = text.replace("\n", " ").replace("\r", " ")
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "\u2026" if "\u2026" else text[:width]
