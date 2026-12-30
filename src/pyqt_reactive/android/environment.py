"""Android APK storage layout, process environment setup, and bundled profile bootstrap.

Importing this module performs zero environment mutations; only an APK entrypoint
invoking ``enter_apk_environment`` configures persistent ``KEPT`` XDG/HOME paths,
pure-Python ``*_NO_EXTENSIONS`` flags, CA bundle locations, and pre-forks the
semaphore-free ``ForkedTemplate`` worker zygote before Qt starts background threads.
"""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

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


def enter_apk_environment_at(
    layout: ApkStorageLayout,
    *,
    prepare_workers: bool = True,
) -> ApkStorageLayout:
    """Configure process environment variables and persistent ``KEPT`` directories for ``layout``."""
    for speedup in PURE_PYTHON_SPEEDUP_ENV_FLAGS:
        os.environ[f"{speedup}_NO_EXTENSIONS"] = "1"
    os.environ["SSL_CERT_FILE"] = str(layout.cacert_path)
    os.environ["PYWAL_CACHE_DIR"] = str(layout.pywal_dir)
    os.environ["XDG_STATE_HOME"] = str(layout.state_dir)
    os.environ["XDG_CONFIG_HOME"] = str(layout.config_dir)
    os.environ["HOME"] = str(layout.home_dir)
    for persistent_dir in (layout.state_dir, layout.config_dir, layout.home_dir):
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
