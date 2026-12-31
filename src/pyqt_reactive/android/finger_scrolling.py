"""Application-level QScroller kinetic finger scrolling for Qt6 desktop & Android."""

from __future__ import annotations

from abc import ABC, abstractmethod
from functools import singledispatch
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QProxyStyle,
    QScroller,
    QScrollerProperties,
    QWidget,
)


@singledispatch
def _grab_scroll_target(_target: object, _gesture: FingerScrollGesture) -> None:
    """Ignore polished targets that do not own a scrollable viewport."""


@_grab_scroll_target.register(QAbstractScrollArea)
def _grab_abstract_scroll_area(area: QAbstractScrollArea, gesture: FingerScrollGesture) -> None:
    gesture.grab(area.viewport())


class FingerScrollGesture(ABC):
    """What a drag on a scroll area's viewport means on this platform."""

    @abstractmethod
    def grab(self, viewport: QWidget) -> None:
        """Make a drag on ``viewport`` scroll it, if this platform's drags should."""

    def attach(self, application: QApplication, granted: FingerScrolling) -> None:
        """Install the proxy style so Qt's C++ polish hook grabs every new scroll area once."""
        for widget in application.allWidgets():
            granted.held(widget)
        granted.setBaseStyle(application.style())
        application.setStyle(granted)

    @staticmethod
    def of_platform() -> FingerScrollGesture:
        """Kinetic touch-as-mouse scrolling on Android; mouse selection + wheel on desktop."""
        return TouchAsMouse() if QGuiApplication.platformName() == "android" else MouseAndWheel()


class TouchAsMouse(FingerScrollGesture):
    """Kinetic fling scrolling tuned for high-DPI mobile screens (8 dp touch slop, 2.8 m/s fling)."""

    START = 8 / 160 * 0.0254
    MAX_VELOCITY = 2.8
    DECELERATION = 0.22
    DRAG_VELOCITY_SMOOTHING = 0.45
    ACCELERATING_FLICK_SPEEDUP = 4.0
    MOUSE_PRESS_DELAY = 0.12

    def attach(self, application: QApplication, granted: FingerScrolling) -> None:
        properties = QScrollerProperties()
        metric = QScrollerProperties.ScrollMetric
        properties.setScrollMetric(metric.DragStartDistance, self.START)
        properties.setScrollMetric(metric.MaximumVelocity, self.MAX_VELOCITY)
        properties.setScrollMetric(metric.DecelerationFactor, self.DECELERATION)
        properties.setScrollMetric(metric.DragVelocitySmoothingFactor, self.DRAG_VELOCITY_SMOOTHING)
        properties.setScrollMetric(metric.AcceleratingFlickSpeedupFactor, self.ACCELERATING_FLICK_SPEEDUP)
        properties.setScrollMetric(metric.MousePressEventDelay, self.MOUSE_PRESS_DELAY)
        QScrollerProperties.setDefaultScrollerProperties(properties)
        super().attach(application, granted)

    def grab(self, viewport: QWidget) -> None:
        if QScroller.grabbedGesture(viewport).value <= Qt.GestureType.CustomGesture.value:
            QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.LeftMouseButtonGesture)


class MouseAndWheel(FingerScrollGesture):
    """Desktop drag selects text or drags rows; wheel and scroll bars scroll."""

    def grab(self, viewport: QWidget) -> None:
        pass

    def attach(self, application: QApplication, granted: FingerScrolling) -> None:
        pass


class FingerScrolling(QProxyStyle):
    """Application-level QProxyStyle grabbing every QAbstractScrollArea viewport on polish."""

    def __init__(self, gesture: FingerScrollGesture, application: QApplication) -> None:
        super().__init__()
        self.setParent(application)
        self.gesture = gesture

    @classmethod
    def install(cls, application: QApplication, gesture: FingerScrollGesture) -> FingerScrolling:
        """Install once per QApplication; subsequent calls return the existing grant."""
        for held in application.findChildren(cls):
            return held
        granted = cls(gesture, application)
        gesture.attach(application, granted)
        return granted

    def held(self, target: object) -> None:
        _grab_scroll_target(target, self.gesture)

    def polish(self, target: QApplication | QWidget | QPalette | Qt.GlobalColor | QColor, /) -> None:
        self.held(target)
        super().polish(target)
