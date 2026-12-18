"""Form widget state for the app. No drawing here, so it can be tested without a terminal."""

from __future__ import annotations

import curses
from typing import Dict, List, Tuple

BACKSPACE_KEYS = (8, 127, getattr(curses, "KEY_BACKSPACE", 263))


class Checklist:
    """Items as (label, enabled, reason). Disabled items can't be chosen."""

    def __init__(self, items: List[Tuple[str, bool, str]]) -> None:
        self.items = list(items)
        self.cursor = 0
        self.checked = set()

    def move(self, delta: int) -> None:
        if self.items:
            self.cursor = max(0, min(len(self.items) - 1, self.cursor + delta))

    def toggle(self) -> None:
        if not self.items or not self.items[self.cursor][1]:
            return
        self.checked ^= {self.cursor}

    def chosen(self) -> List[str]:
        return [label for i, (label, _ok, _r) in enumerate(self.items) if i in self.checked]

    @property
    def value(self) -> List[str]:
        return self.chosen()


class Choice:
    def __init__(self, options: List[str], default: str) -> None:
        self.options = list(options)
        self.index = self.options.index(default) if default in self.options else 0

    def move(self, delta: int) -> None:
        if self.options:
            self.index = (self.index + delta) % len(self.options)

    def set(self, value: str) -> None:
        if value in self.options:
            self.index = self.options.index(value)

    @property
    def value(self) -> str:
        return self.options[self.index] if self.options else ""


class TextField:
    def __init__(self, value: str = "", limit: int = 120) -> None:
        self.value = value[:limit]
        self.limit = limit

    def key(self, ch: int) -> None:
        if ch in BACKSPACE_KEYS:
            self.value = self.value[:-1]
        elif 32 <= ch < 0x110000 and ch != 127 and chr(ch).isprintable() and len(self.value) < self.limit:
            self.value += chr(ch)


class Form:
    """Named fields; ``visible`` can be replaced to hide fields that depend on others."""

    def __init__(self, fields: List[Tuple[str, object]]) -> None:
        self.fields = list(fields)
        self.focus = self.fields[0][0] if self.fields else ""

    def visible(self, name: str) -> bool:
        return True

    def names(self) -> List[str]:
        return [name for name, _w in self.fields if self.visible(name)]

    def widget(self, name: str):
        return dict(self.fields)[name]

    def _step(self, delta: int) -> None:
        names = self.names()
        if not names:
            return
        index = names.index(self.focus) if self.focus in names else 0
        self.focus = names[max(0, min(len(names) - 1, index + delta))]

    def next(self) -> None:
        self._step(1)

    def prev(self) -> None:
        self._step(-1)

    def values(self) -> Dict[str, object]:
        return {name: widget.value for name, widget in self.fields if self.visible(name)}
