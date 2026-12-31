"""The application's grant of finger scrolling holds a scroll area once via `QProxyStyle.polish`
with zero application-wide event filter overhead."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QListWidget,
    QScrollArea,
    QScroller,
    QScrollerProperties,
    QStyleFactory,
    QWidget,
)

from pyqt_reactive.android.finger_scrolling import (  # noqa: E402
    FingerScrollGesture,
    FingerScrolling,
    MouseAndWheel,
    TouchAsMouse,
)


class Grabbed(FingerScrollGesture):
    def __init__(self) -> None:
        self.viewports: list[QWidget] = []

    def grab(self, viewport: QWidget) -> None:
        self.viewports.append(viewport)


def test_a_scroll_area_is_held_at_its_polish_via_proxy_style() -> None:
    application = QApplication.instance() or QApplication([])
    gesture = Grabbed()
    granted = FingerScrolling(gesture, application)
    plain, scrolling = QWidget(), QListWidget()
    try:
        granted.polish(plain)
        assert gesture.viewports == []
        granted.polish(scrolling)
        assert gesture.viewports == [scrolling.viewport()]
    finally:
        plain.deleteLater()
        scrolling.deleteLater()
        granted.setParent(None)
        granted.deleteLater()


@contextmanager
def _restored_application_style(application: QApplication) -> Iterator[None]:
    prior_stylesheet = application.styleSheet()
    application.setStyleSheet("")
    prior_style_name = application.style().name()
    try:
        yield
    finally:
        application.setStyleSheet("")
        restored_style = QStyleFactory.create(prior_style_name)
        if restored_style is not None:
            application.setStyle(restored_style)
        if prior_stylesheet:
            application.setStyleSheet(prior_stylesheet)
        QScrollerProperties.unsetDefaultScrollerProperties()


def test_touch_attaches_proxy_style_to_real_application() -> None:
    application = QApplication.instance() or QApplication([])
    with _restored_application_style(application):
        desktop_grant = FingerScrolling(MouseAndWheel(), application)
        touch_grant = FingerScrolling(TouchAsMouse(), application)
        themed_list = QListWidget()
        try:
            before_style = application.style()
            MouseAndWheel().attach(application, desktop_grant)
            assert application.style() is before_style

            TouchAsMouse().attach(application, touch_grant)
            assert application.style() is touch_grant
            assert touch_grant.baseStyle() is before_style

            application.setStyleSheet("QListWidget { background: #111111; }")
            themed_list.show()
            application.processEvents()
            assert QScroller.grabbedGesture(themed_list.viewport()).value > Qt.GestureType.CustomGesture.value
        finally:
            QScroller.ungrabGesture(themed_list.viewport())
            themed_list.deleteLater()
            desktop_grant.setParent(None)


def test_touch_grab_is_idempotent_across_repolish() -> None:
    """Repeated `polish()` calls must keep the same QScroller gesture ID instead of
    unregistering and deleting the active `QFlickGestureRecognizer`."""
    application = QApplication.instance() or QApplication([])
    gesture = TouchAsMouse()
    granted = FingerScrolling(gesture, application)
    area = QScrollArea()
    try:
        vp = area.viewport()
        granted.polish(area)
        first = QScroller.grabbedGesture(vp)
        assert first.value > Qt.GestureType.CustomGesture.value
        for _ in range(5):
            granted.polish(area)
            gesture.grab(vp)
            assert QScroller.grabbedGesture(vp) == first
    finally:
        QScroller.ungrabGesture(area.viewport())
        area.deleteLater()
        granted.setParent(None)
        granted.deleteLater()


def test_a_page_follows_a_finger_after_androids_touch_slop() -> None:
    """Qt's own 5 mm left the page still under a moving finger, then jumping to it:
    3 mm of drag scrolls it once TouchAsMouse properties are attached."""
    application = QApplication.instance() or QApplication([])
    granted = FingerScrolling(TouchAsMouse(), application)

    def dragged(millimetres: float) -> int:
        rows = QListWidget()
        rows.addItems([f"row {index}" for index in range(400)])
        rows.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        rows.resize(400, 800)
        rows.show()
        application.processEvents()
        bar, view = rows.verticalScrollBar(), rows.viewport()
        TouchAsMouse().grab(view)
        bar.setValue(2000)
        pixels = round(
            millimetres / 25.4 * application.primaryScreen().physicalDotsPerInchY()
        )
        QTest.mousePress(
            view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(200, 600),
        )
        for step in range(1, pixels + 1):
            QTest.qWait(8)
            QTest.mouseMove(view, QPoint(200, 600 - step))
        application.processEvents()
        moved = bar.value() - 2000
        QTest.mouseRelease(
            view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(200, 600 - pixels),
        )
        QScroller.scroller(view).stop()
        rows.deleteLater()
        application.processEvents()
        return moved

    QScrollerProperties.unsetDefaultScrollerProperties()
    with _restored_application_style(application):
        assert dragged(3) == 0
        TouchAsMouse().attach(application, granted)
        assert dragged(3) > 0
