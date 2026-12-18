"""Small ASCII art pieces and history graphs used to fill dashboard panels.

All art is plain 7-bit ASCII so it renders on any terminal; graphs use
Unicode block elements when the locale supports them.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

ArtLines = Tuple[str, ...]

PANEL_ART = {
    "chip": (
        "   | | | |",
        " .-+-+-+-+-.",
        "-|         |-",
        "-|  [CPU]  |-",
        "-|         |-",
        " '-+-+-+-+-'",
        "   | | | |",
    ),
    "disk": (
        "  .-------.",
        " (         )",
        " |'-------'|",
        " |         |",
        " |       o |",
        "  '-------'",
    ),
    "gear": (
        "   _  _  _",
        "  ( \\/ \\/ )",
        " _/  .-.  \\_",
        "(_  ( o )  _)",
        "  \\  '-'  /",
        "  (_/\\_/\\_)",
    ),
}

_FAMILIES = (
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("qwq", "qwen"),
    ("gemma", "gemma"),
    ("mistral", "mistral"),
    ("mixtral", "mistral"),
    ("devstral", "mistral"),
    ("magistral", "mistral"),
    ("codestral", "mistral"),
    ("phi", "phi"),
    ("llama", "llama"),
    ("llava", "llama"),
    ("codellama", "llama"),
)


_BLOCKS = " \u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
_ASCII = " ..::||##"


def graph(
    values: Sequence[float],
    width: int,
    rows: int,
    top: Optional[float] = 100.0,
    utf8: bool = True,
) -> List[str]:
    """Render *values* (oldest first) as a *rows*-tall bar graph.

    The newest sample is on the right; missing history is left blank.
    ``top=None`` autoscales to the largest value in view.
    """
    width = max(1, width)
    rows = max(1, rows)
    view = list(values)[-width:]
    scale = top if top else max(view + [0.0]) or 1.0
    chars = _BLOCKS if utf8 else _ASCII
    pad = width - len(view)
    out: List[str] = []
    for row in range(rows - 1, -1, -1):
        cells = []
        for value in view:
            level = max(0.0, min(1.0, value / scale)) * rows * 8
            fill = int(round(level - row * 8))
            if row == 0 and value > 0 and fill <= 0:
                fill = 1  # show a sliver for any non-zero sample
            cells.append(chars[max(0, min(8, fill))])
        out.append(" " * pad + "".join(cells))
    return out
