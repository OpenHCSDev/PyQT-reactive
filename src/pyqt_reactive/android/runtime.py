"""Android Qt6 APK storage layout, process environment setup, lifecycle journal, and Bionic memory purge.

Importing this module performs zero environment mutations and constructs no ``QApplication``;
only an APK entrypoint invoking ``enter_apk_environment`` configures persistent ``KEPT``
XDG/HOME paths, pure-Python ``*_NO_EXTENSIONS`` flags, CA bundle locations, and pre-forks
the semaphore-free ``ForkedTemplate`` worker zygote before Qt starts background threads.
"""

from __future__ import annotations

import ctypes
import gc
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, TextIO

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QSurfaceFormat
from PySide6.QtWidgets import QApplication
from zmqruntime.remote_access import (
    HeldUiProfiles,
    ProcessRemoteServiceAccess,
    UiConnectionProfile,
)

ANDROID_APK_APP_DIR_ENV = "OPENHCS_APK_APP_DIR"
ANDROID_IME_INSET_FILE_ENV = "QT_ANDROID_IME_INSET_FILE"
LEGACY_TOAD_IME_INSET_FILE_ENV = "TOAD_IME_INSET_FILE"

PURE_PYTHON_SPEEDUP_ENV_FLAGS: tuple[str, ...] = (
    "AIOHTTP",
    "MULTIDICT",
    "YARL",
    "FROZENLIST",
    "PROPCACHE",
)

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


@dataclass(frozen=True)
class ApkStorageLayout:
    """Canonical Android p4a directory layout separating unpacked ``app_dir`` from persistent ``kept_dir``."""

    app_dir: Path
    kept_dir: Path
    cacert_path: Path
    pywal_dir: Path
    bundled_profile_path: Path
    state_dir: Path
    config_dir: Path
    home_dir: Path
    lifecycle_log_path: Path

    @classmethod
    def for_app_dir(cls, app_dir: Path) -> ApkStorageLayout:
        resolved_app = app_dir.resolve()
        kept = resolved_app.parent
        state = kept / "state"
        return cls(
            app_dir=resolved_app,
            kept_dir=kept,
            cacert_path=resolved_app / "cacert.pem",
            pywal_dir=resolved_app / "wal",
            bundled_profile_path=resolved_app / "profile.json",
            state_dir=state,
            config_dir=kept / "config",
            home_dir=kept / "home",
            lifecycle_log_path=state / "android-lifecycle.log",
        )

    @classmethod
    def from_package_file(cls, package_file: str | Path) -> ApkStorageLayout:
        configured = os.environ.get(ANDROID_APK_APP_DIR_ENV, "").strip()
        if configured:
            return cls.for_app_dir(Path(configured))
        return cls.for_app_dir(Path(package_file).resolve().parent.parent)

    @classmethod
    def current(cls) -> ApkStorageLayout:
        configured = os.environ.get(ANDROID_APK_APP_DIR_ENV, "").strip()
        if configured:
            return cls.for_app_dir(Path(configured))
        return cls.for_app_dir(Path(__file__).resolve().parent.parent.parent)

    def open_session_record(self, *, started_at: float = 0.0) -> SessionRecord:
        """Open the line-buffered Android lifecycle journal for this storage layout."""
        return SessionRecord(self.lifecycle_log_path, started_at=started_at)


def enter_apk_environment_at(
    layout: ApkStorageLayout,
    *,
    prepare_workers: bool = True,
) -> ApkStorageLayout:
    """Configure process environment variables and persistent ``KEPT`` directories for ``layout``."""
    for speedup in PURE_PYTHON_SPEEDUP_ENV_FLAGS:
        os.environ[f"{speedup}_NO_EXTENSIONS"] = "1"
    os.environ[ANDROID_APK_APP_DIR_ENV] = str(layout.app_dir)
    os.environ["SSL_CERT_FILE"] = str(layout.cacert_path)
    os.environ["PYWAL_CACHE_DIR"] = str(layout.pywal_dir)
    os.environ["XDG_STATE_HOME"] = str(layout.state_dir)
    os.environ["XDG_CONFIG_HOME"] = str(layout.config_dir)
    os.environ["HOME"] = str(layout.home_dir)
    for persistent_dir in (layout.kept_dir, layout.state_dir, layout.config_dir, layout.home_dir):
        persistent_dir.mkdir(parents=True, exist_ok=True)
    if prepare_workers:
        ProcessRemoteServiceAccess.prepare_platform_workers()
    return layout


def enter_apk_environment() -> ApkStorageLayout:
    """Zero-argument APK entrypoint hook invoked by ``release-ops android`` ``main.py``."""
    return enter_apk_environment_at(ApkStorageLayout.current(), prepare_workers=True)


class BundledProfileBootstrap(ABC):
    """Nominal outcome of bootstrapping an APK's bundled ``profile.json`` into ``HeldUiProfiles``."""

    @abstractmethod
    def startup_label(self) -> str:
        """Human-readable host label describing this bootstrap target."""


@dataclass(frozen=True)
class NoBundledProfile(BundledProfileBootstrap):
    """Neither a bundled ``profile.json`` nor a valid held profile exists yet."""

    def startup_label(self) -> str:
        return "Offline Preview (Unpaired)"


@dataclass(frozen=True)
class OpenedHeldProfile(BundledProfileBootstrap):
    """Valid held ``UiConnectionProfile`` selected from ``HeldUiProfiles``."""

    path: Path
    profile: UiConnectionProfile

    def startup_label(self) -> str:
        return f"{self.path.stem} ({self.profile.endpoint.host})"


@dataclass(frozen=True)
class OpenedExpiredBundledProfile(BundledProfileBootstrap):
    """All held and bundled profiles are expired; surface expiry notice and host switcher."""

    profile: UiConnectionProfile

    def startup_label(self) -> str:
        return f"{self.profile.endpoint.host}:{self.profile.endpoint.url.port}"


def _can_hold_fresh_bundled_profile(
    store: HeldUiProfiles,
    bundled: UiConnectionProfile,
    *,
    has_matching_endpoint: bool,
    now: float,
) -> bool:
    if has_matching_endpoint or bundled.is_expired_at(now):
        return False
    return not store.profile_path_for(bundled).exists()


def bootstrap_bundled_profile(
    store: HeldUiProfiles,
    layout: ApkStorageLayout,
    *,
    now: float = 0.0,
) -> BundledProfileBootstrap:
    """Hold ``layout.bundled_profile_path`` on first start and resolve the active launch profile."""
    effective_now = now if now > 0.0 else time.time()
    bundled_file = layout.bundled_profile_path
    if bundled_file.is_file():
        bundled_file.parent.chmod(0o700)
        bundled_file.chmod(0o600)
        bundled = UiConnectionProfile.read(bundled_file)
        held_entries = store.held(effective_now)
        if not held_entries and bundled.is_expired_at(effective_now):
            return OpenedExpiredBundledProfile(profile=bundled)
        has_matching_endpoint = any(
            candidate.endpoint == bundled.endpoint
            for entry in held_entries
            for candidate in entry.openable_profiles()
        )
        if _can_hold_fresh_bundled_profile(
            store,
            bundled,
            has_matching_endpoint=has_matching_endpoint,
            now=effective_now,
        ):
            store.hold_profile(bundled)
            held_entries = store.held(effective_now)
        for entry in held_entries:
            for candidate in entry.openable_profiles():
                if candidate.endpoint == bundled.endpoint:
                    return OpenedHeldProfile(path=entry.path, profile=candidate)
    for entry in store.held(effective_now):
        for candidate in entry.openable_profiles():
            return OpenedHeldProfile(path=entry.path, profile=candidate)
    return NoBundledProfile()


def settled_states(announced: Qt.ApplicationState) -> tuple[Qt.ApplicationState, ...]:
    """Reconcile an announced ``applicationStateChanged`` transition against live ``QApplication.applicationState()``."""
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
            self.write(time.time(), settled.name or str(settled))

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
    """Convert pixel-sized Android platform theme fonts to point sizes without losing per-class fonts."""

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
