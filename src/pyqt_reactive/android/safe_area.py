"""Android 15 edge-to-edge system-bar & soft-keyboard IME inset watcher for Qt6 widgets."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QMargins, QObject, QTimer
from PySide6.QtWidgets import QWidget

from pyqt_reactive.android.environment import (
    ANDROID_IME_INSET_FILE_ENV,
    LEGACY_TOAD_IME_INSET_FILE_ENV,
)

KEYBOARD_MARGIN_THRESHOLD: int = 100


class RestingBottomMargin(ABC):
    """Nominal resting system-navigation bottom margin before soft-keyboard presentation."""

    @abstractmethod
    def clamp_dismissed(self, reported_bottom: int) -> int:
        """Clamp stale post-dismissal ``safeAreaMargins().bottom()`` to the resting bar height."""


@dataclass(frozen=True)
class UnrecordedBottomMargin(RestingBottomMargin):
    """No pre-keyboard resting bottom margin has been observed yet."""

    def clamp_dismissed(self, reported_bottom: int) -> int:
        return reported_bottom


@dataclass(frozen=True)
class RecordedBottomMargin(RestingBottomMargin):
    """Observed resting navigation-bar bottom margin in logical dp."""

    bottom_dp: int

    def clamp_dismissed(self, reported_bottom: int) -> int:
        return min(reported_bottom, self.bottom_dp)


class ImeInsetReading(ABC):
    """Nominal reading of ``FormGenQtActivity``'s atomic ``QT_ANDROID_IME_INSET_FILE`` handoff."""

    @abstractmethod
    def resolve_bottom(self, reported_bottom: int, resting: RestingBottomMargin) -> int:
        """Combine Qt's ``safeAreaMargins().bottom()`` with the authoritative Activity IME reading."""


@dataclass(frozen=True)
class UnreadImeInset(ImeInsetReading):
    """Not running under an Android IME inset handoff file."""

    def resolve_bottom(self, reported_bottom: int, resting: RestingBottomMargin) -> int:
        del resting
        return reported_bottom


@dataclass(frozen=True)
class DismissedImeInset(ImeInsetReading):
    """Soft keyboard is explicitly dismissed (``0`` px in ``QT_ANDROID_IME_INSET_FILE``)."""

    def resolve_bottom(self, reported_bottom: int, resting: RestingBottomMargin) -> int:
        return resting.clamp_dismissed(reported_bottom)


@dataclass(frozen=True)
class ActiveImeInset(ImeInsetReading):
    """Soft keyboard is visible with height ``bottom_dp`` in logical dp."""

    bottom_dp: int

    def resolve_bottom(self, reported_bottom: int, resting: RestingBottomMargin) -> int:
        del resting
        return max(reported_bottom, self.bottom_dp)


class _ImeInsetSource(ABC):
    """Nominal configured or absent IME inset handoff file source."""

    @abstractmethod
    def read(self, device_pixel_ratio: float) -> ImeInsetReading:
        """Read current IME inset in logical dp."""

    @abstractmethod
    def install_watches(self, watcher: QFileSystemWatcher) -> None:
        """Register file and parent-directory watches on ``watcher``."""

    @abstractmethod
    def refresh_file_watch(self, watcher: QFileSystemWatcher) -> None:
        """Re-attach leaf file watch after atomic rename replacement."""


@dataclass(frozen=True)
class _AbsentImeInsetSource(_ImeInsetSource):
    def read(self, device_pixel_ratio: float) -> ImeInsetReading:
        del device_pixel_ratio
        return UnreadImeInset()

    def install_watches(self, watcher: QFileSystemWatcher) -> None:
        del watcher

    def refresh_file_watch(self, watcher: QFileSystemWatcher) -> None:
        del watcher


@dataclass(frozen=True)
class _FileImeInsetSource(_ImeInsetSource):
    path: Path

    def read(self, device_pixel_ratio: float) -> ImeInsetReading:
        try:
            text = self.path.read_text(encoding="ascii").strip()
            ime_px = int(text) if text else 0
        except (OSError, ValueError):
            return UnreadImeInset()
        if ime_px <= 0:
            return DismissedImeInset()
        effective_dpr = max(1.0, device_pixel_ratio)
        return ActiveImeInset(bottom_dp=round(ime_px / effective_dpr))

    def install_watches(self, watcher: QFileSystemWatcher) -> None:
        if self.path.parent.is_dir():
            watcher.addPath(str(self.path.parent))
        if self.path.is_file():
            watcher.addPath(str(self.path))

    def refresh_file_watch(self, watcher: QFileSystemWatcher) -> None:
        if self.path.is_file():
            watcher.addPath(str(self.path))


def _resolve_ime_inset_source() -> _ImeInsetSource:
    for env_key in (ANDROID_IME_INSET_FILE_ENV, LEGACY_TOAD_IME_INSET_FILE_ENV):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return _FileImeInsetSource(path=Path(raw))
    return _AbsentImeInsetSource()


def read_ime_inset(device_pixel_ratio: float) -> ImeInsetReading:
    """Read ``QT_ANDROID_IME_INSET_FILE`` (or legacy ``TOAD_IME_INSET_FILE``) in logical dp."""
    return _resolve_ime_inset_source().read(device_pixel_ratio)


@dataclass(frozen=True)
class ResolvedSafeArea:
    """Authoritative logical-dp safe-area margins and soft-keyboard visibility state."""

    margins: QMargins
    keyboard_visible: bool


def _apply_widget_contents_margins(widget: QWidget, safe_area: ResolvedSafeArea) -> None:
    m = safe_area.margins
    widget.setContentsMargins(m.left(), m.top(), m.right(), m.bottom())


class QtAndroidSafeAreaWatcher(QObject):
    """Watches Qt6 ``QWindow.safeAreaMargins`` and ``QT_ANDROID_IME_INSET_FILE`` for ``target``."""

    def __init__(
        self,
        target: QWidget,
        *sinks: Callable[[ResolvedSafeArea], None],
    ) -> None:
        super().__init__(target)
        self._target = target
        self._sinks: tuple[Callable[[ResolvedSafeArea], None], ...] = sinks or (
            partial(_apply_widget_contents_margins, target),
        )
        self._resting_bottom: RestingBottomMargin = UnrecordedBottomMargin()
        self._last_safe_area = ResolvedSafeArea(QMargins(0, 0, 0, 0), keyboard_visible=False)
        self._watcher = QFileSystemWatcher(self)
        self._install_ime_file_watches()

    @property
    def last_safe_area(self) -> ResolvedSafeArea:
        return self._last_safe_area

    def _install_ime_file_watches(self) -> None:
        source = _resolve_ime_inset_source()
        source.install_watches(self._watcher)
        self._watcher.fileChanged.connect(self._schedule_resync)
        self._watcher.directoryChanged.connect(self._on_directory_changed)

    def _on_directory_changed(self, _directory: str) -> None:
        _resolve_ime_inset_source().refresh_file_watch(self._watcher)
        self._schedule_resync()

    def _schedule_resync(self, *_ignored: object) -> None:
        QTimer.singleShot(0, self.resync)

    def _window_safe_margins(self) -> QMargins:
        handle = self._target.windowHandle()
        if bool(handle):
            return handle.safeAreaMargins()
        return QMargins(0, 0, 0, 0)

    def bind_window_handle(self) -> None:
        """Connect ``QWindow.safeAreaMarginsChanged`` once ``target.windowHandle()`` exists."""
        handle = self._target.windowHandle()
        if bool(handle):
            handle.safeAreaMarginsChanged.connect(self._schedule_resync)
        self.resync()

    def compute_safe_area(self, reported: QMargins) -> ResolvedSafeArea:
        if 0 < reported.bottom() < KEYBOARD_MARGIN_THRESHOLD:
            self._resting_bottom = RecordedBottomMargin(bottom_dp=reported.bottom())
        reading = read_ime_inset(float(self._target.devicePixelRatioF()))
        bottom = reading.resolve_bottom(reported.bottom(), self._resting_bottom)
        if 0 < bottom < KEYBOARD_MARGIN_THRESHOLD:
            self._resting_bottom = RecordedBottomMargin(bottom_dp=bottom)
        resolved_margins = QMargins(reported.left(), reported.top(), reported.right(), bottom)
        return ResolvedSafeArea(
            margins=resolved_margins,
            keyboard_visible=bottom >= KEYBOARD_MARGIN_THRESHOLD,
        )

    def resync(self) -> ResolvedSafeArea:
        safe_area = self.compute_safe_area(self._window_safe_margins())
        self._last_safe_area = safe_area
        for sink in self._sinks:
            sink(safe_area)
        return safe_area
