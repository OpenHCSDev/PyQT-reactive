"""Shared spacing tokens and C++-safe layout draining for Qt widget layouts."""

from __future__ import annotations

from enum import IntEnum

import shiboken6
from PySide6.QtWidgets import QLayout


def drain_layout_items(layout: QLayout, *, keep: int = 0, delete_widgets: bool = False) -> None:
    """Remove layout items down to ``keep`` trailing items and immediately release each
    ``QLayoutItem`` wrapper (optionally unparenting and scheduling widget deletion).
    """
    while layout.count() > keep:
        item = layout.takeAt(0)
        if item is None:
            continue
        if delete_widgets and (widget := item.widget()) is not None:
            widget.setParent(None)
            widget.deleteLater()
        if shiboken6.isValid(item):
            shiboken6.delete(item)


def delete_layout_widgets(layout: QLayout, *, keep: int = 0) -> None:
    """Remove and schedule deletion of every widget in ``layout`` down to ``keep`` trailing items."""
    drain_layout_items(layout, keep=keep, delete_widgets=True)


def scaled_px(base: int, percent: int, *, minimum: int = 1) -> int:
    """Scale a logical pixel measure ``base`` by UI zoom ``percent`` (50-200%)."""
    return max(minimum, round(base * percent / 100.0))


class UiGap(IntEnum):
    """Pixel-sized spacing tokens shared across Qt panels, forms, and dialogs."""

    tight = 2
    normal = 4
    loose = 6
    frame = 8
    wide = 10
    dialog = 12
    page = 24

    def scaled(self, percent: int) -> int:
        return scaled_px(int(self), percent, minimum=1 if self > 0 else 0)
