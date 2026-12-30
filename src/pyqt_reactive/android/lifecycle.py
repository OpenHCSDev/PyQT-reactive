"""Qt6 Android lifecycle reconciliation, Bionic memory purge, DPI rounding, and EGL setup."""

from __future__ import annotations

import ctypes
import gc
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, TextIO

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QSurfaceFormat
from PySide6.QtWidgets import QApplication

_THEME_FONT_CLASSES: tuple[str, ...] = (
    "QAbstractButton",
    "QAbstractItemView",
    "QCheckBox",
    "QComboBox",
    "QComboMenuItem",
    "QDockWidget",
    "QGroupBox",
    "QHeaderView",
    "QItemView",
    "QLabel",
    "QLineEdit",
    "QListView",
    "QMdiSubWindowTitleBar",
    "QMenu",
    "QMenuBar",
    "QMessageBox",
    "QPlainTextEdit",
    "QPushButton",
    "QRadioButton",
    "QSpinBox",
    "QTabBar",
    "QTabWidget",
    "QTextEdit",
    "QTipLabel",
    "QToolBar",
    "QToolBox",
    "QToolButton",
    "QTreeView",
    "QWidget",
)


def settled_states(announced: Qt.ApplicationState) -> tuple[Qt.ApplicationState, ...]:
    """Reconcile an announced ``applicationStateChanged`` transition against live ``QApplication.applicationState()``.

    Android's JNI lifecycle thread and Qt's main thread can deliver ``Active, Suspended, Inactive``
    out of order when a cold-start or resume burst drains together; appending the live settled
    ``QApplication.applicationState()`` ensures subscribers never remain wedged in ``Suspended``.
    """
    return tuple(dict.fromkeys((announced, QApplication.applicationState())))


class SessionRecord:
    """Single-run line-buffered Android lifecycle journal retaining ``previous`` run history."""

    def __init__(self, log_path: Path, *, started_at: float = 0.0) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._stream: TextIO = log_path.open("a+", buffering=1, encoding="utf-8")
        self._stream.seek(0)
        self.previous: tuple[str, ...] = tuple(self._stream.read().splitlines())
        self._stream.seek(0)
        self._stream.truncate()
        self._closed = False
        when = started_at if started_at > 0.0 else time.time()
        self.write(when, "started")

    def write(self, when: float, event: str) -> None:
        if not self._closed:
            self._stream.write(f"{when:.0f} {event}\n")

    def changed(self, state: Qt.ApplicationState) -> None:
        for settled in settled_states(state):
            self.write(time.time(), settled.name)

    def ended(self, outcome: str) -> None:
        if not self._closed:
            self.write(time.time(), outcome)
            self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._stream.close()


class _AllocatorPurge(ABC):
    """Nominal C-allocator arena purge strategy avoiding nullable ``CDLL`` checks."""

    @abstractmethod
    def purge(self, option: int) -> None:
        """Return unused heap pages to the OS kernel when supported."""


@dataclass(frozen=True)
class _NoopAllocatorPurge(_AllocatorPurge):
    def purge(self, option: int) -> None:
        del option


@dataclass(frozen=True)
class _MalloptAllocatorPurge(_AllocatorPurge):
    libc: ctypes.CDLL

    def purge(self, option: int) -> None:
        self.libc.mallopt(option, 0)


def _resolve_allocator_purge() -> _AllocatorPurge:
    try:
        libc = ctypes.CDLL("libc.so")
    except OSError:
        return _NoopAllocatorPurge()
    if hasattr(libc, "mallopt"):
        return _MalloptAllocatorPurge(libc=libc)
    return _NoopAllocatorPurge()


class SuspendedMemory:
    """Purge Python cyclic garbage and Bionic Scudo/jemalloc arenas on ``ApplicationSuspended``."""

    M_PURGE: ClassVar[int] = -101

    def __init__(self) -> None:
        self._allocator: _AllocatorPurge = _resolve_allocator_purge()

    def changed(self, state: Qt.ApplicationState) -> None:
        if state == Qt.ApplicationState.ApplicationSuspended:
            QTimer.singleShot(0, self.release)

    def release(self) -> None:
        gc.collect()
        self._allocator.purge(self.M_PURGE)


def whole_pixel_ratio() -> None:
    """Round fractional mobile DPR (e.g. Pixel 8a ``2.625 -> 3.0``) so ``QBackingStore::scroll`` aligns on whole pixels."""
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.Round
    )


def configure_surface_format() -> None:
    """Configure non-blocking opaque EGL ``QSurfaceFormat`` (``swapInterval=0``, ``alphaBufferSize=0``) for 120 Hz SurfaceFlinger."""
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSwapInterval(0)
    fmt.setAlphaBufferSize(0)
    QSurfaceFormat.setDefaultFormat(fmt)


def fonts_in_points() -> None:
    """Convert pixel-sized Android platform theme fonts to point sizes without losing per-class fonts.

    Qt-for-Android logical DPI is 72 (1 pt == 1 px), and calling ``QApplication.setFont`` clears
    per-class theme fonts unless all class fonts are snapshot before setting the application default.
    """

    def in_points(font: QFont) -> QFont:
        updated = QFont(font)
        if updated.pixelSize() > 0:
            updated.setPointSizeF(float(updated.pixelSize()))
        return updated

    default = QApplication.font()
    of_class = {name: QApplication.font(name) for name in _THEME_FONT_CLASSES}
    QApplication.setFont(in_points(default))
    for name, font in of_class.items():
        if font != default:
            QApplication.setFont(in_points(font), name)


def prepare_android_qt_pre_app() -> None:
    """Apply pre-``QApplication`` high-DPI and EGL surface settings."""
    whole_pixel_ratio()
    configure_surface_format()


def prepare_android_qt_post_app() -> None:
    """Normalize Android theme fonts immediately after ``QApplication`` construction."""
    fonts_in_points()
