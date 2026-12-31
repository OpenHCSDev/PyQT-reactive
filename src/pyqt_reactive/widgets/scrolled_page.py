"""Single-viewport vertical scroll page inheriting ReflowingVerticalScrollArea."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget

from pyqt_reactive.widgets.shared.reflowing_vertical_scroll_area import (
    ReflowingVerticalScrollArea,
)


class QtScrolledPage(ReflowingVerticalScrollArea):
    """A column of content in one viewport that scrolls only vertically.

    Inherits viewport-owned horizontal containment and overlay-scrollbar margin
    reservation from ``ReflowingVerticalScrollArea`` while providing ``self.column``
    and page resource teardown.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        body = QWidget(self)
        body.setObjectName("qt-scrolled-page")
        body.setAutoFillBackground(False)
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.setWidget(body)

    def _release_page_resources(self) -> None:
        """Hook for subclasses to cancel tasks and unsubscribe before ``deleteLater``."""

    def release_page(self) -> None:
        self._release_page_resources()
        self.deleteLater()
