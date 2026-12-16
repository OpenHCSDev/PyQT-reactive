"""Shared form body composition for tree-backed parameter editors."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QScrollArea, QSplitter, QWidget

from pyqt_reactive.widgets.shared.reflowing_vertical_scroll_area import (
    ReflowingVerticalScrollArea,
)


class CollapsibleSplitterHelper(QObject):
    """Double-click toggle for a splitter's collapsible panel."""

    def __init__(self, splitter: QSplitter, left_panel_index: int = 0) -> None:
        super().__init__(splitter)
        self.splitter = splitter
        self.left_panel_index = left_panel_index
        self._tree_visible = True
        self._tree_last_size = 300
        handle = self.splitter.handle(1)
        if handle is not None:
            handle.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonDblClick:
            self.toggle_visibility()
            return True
        return False

    def toggle_visibility(self) -> None:
        """Toggle left panel visibility by collapsing or expanding."""
        sizes = self.splitter.sizes()
        total = sum(sizes)
        if self._tree_visible and sizes[self.left_panel_index] > 0:
            self._tree_last_size = sizes[self.left_panel_index]
            left_size = 0
            self._tree_visible = False
        else:
            left_size = min(self._tree_last_size, total - 100)
            self._tree_visible = True
        new_sizes = [0] * len(sizes)
        new_sizes[self.left_panel_index] = left_size
        for i in range(len(sizes)):
            if i != self.left_panel_index:
                new_sizes[i] = total - left_size
                break
        self.splitter.setSizes(new_sizes)

    def set_initial_size(self, size: int) -> None:
        """Set the initial size to remember when collapsed."""
        self._tree_last_size = size


@dataclass(frozen=True)
class ScrollableFormBodyParts:
    """Widgets created for a scrollable form body."""

    body_widget: QWidget
    scroll_area: QScrollArea
    tree_widget: QWidget | None
    splitter: QSplitter | None
    splitter_helper: CollapsibleSplitterHelper | None


def create_scrollable_form_body(
    *,
    form_widget: QWidget,
    tree_widget: QWidget | None = None,
    tree_initial_size: int = 300,
    form_initial_size: int = 700,
    parent: QWidget | None = None,
) -> ScrollableFormBodyParts:
    """Create a scrollable form with an optional collapsible navigation tree."""
    scroll_area = ReflowingVerticalScrollArea(parent)
    scroll_area.setWidget(form_widget)

    if tree_widget is None:
        return ScrollableFormBodyParts(
            body_widget=scroll_area,
            scroll_area=scroll_area,
            tree_widget=None,
            splitter=None,
            splitter_helper=None,
        )

    splitter = QSplitter(Qt.Orientation.Horizontal, parent)
    splitter.setChildrenCollapsible(True)
    splitter.setHandleWidth(5)
    splitter.addWidget(tree_widget)
    splitter.addWidget(scroll_area)
    splitter.setSizes([tree_initial_size, form_initial_size])

    splitter_helper = CollapsibleSplitterHelper(splitter, left_panel_index=0)
    splitter_helper.set_initial_size(tree_initial_size)

    return ScrollableFormBodyParts(
        body_widget=splitter,
        scroll_area=scroll_area,
        tree_widget=tree_widget,
        splitter=splitter,
        splitter_helper=splitter_helper,
    )
