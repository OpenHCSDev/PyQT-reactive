"""End-to-end verification of hoisted Android Qt6 runtime, zero-numpy QImage rendering, and live-push QtRemoteFormGenWindow."""

from __future__ import annotations

import os
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from arraybridge.wire_frame import ArrayWireFrame, ArrayWireHeader
from formbridge.remote_studio import (
    CallableStudioRunController,
    FormGenRemoteService,
    StudioChannelFrame,
    StudioFrameBatchResult,
    StudioMutateFieldsRequest,
    StudioRunPhase,
    StudioRunStatusResult,
)
from PySide6.QtCore import QMargins, Qt
from PySide6.QtGui import QFont, QGuiApplication, QImage, QSurfaceFormat
from PySide6.QtWidgets import QApplication, QWidget
from python_introspect.nominal import DeclaredRecord, FieldCodec
from zmqruntime.remote_access import (
    DEFAULT_RPC_PATH,
    BearerSecret,
    HeldUiProfiles,
    HttpsEndpoint,
    UiConnectionProfile,
    UiCredential,
)
from arraybridge.wire_frame import ArrayWireFrame, ArrayWireHeader
from zmqruntime.transfer import RemoteStreamTransferPayload

from pyqt_reactive.android import (
    ANDROID_APK_APP_DIR_ENV,
    ANDROID_IME_INSET_FILE_ENV,
    PURE_PYTHON_SPEEDUP_ENV_FLAGS,
    ActiveImeInset,
    ApkStorageLayout,
    DismissedImeInset,
    NoBundledProfile,
    OpenedExpiredBundledProfile,
    OpenedHeldProfile,
    QtAndroidSafeAreaWatcher,
    SessionRecord,
    SuspendedMemory,
    bootstrap_bundled_profile,
    configure_surface_format,
    enter_apk_environment_at,
    fonts_in_points,
    read_ime_inset,
    settled_states,
    whole_pixel_ratio,
)
from pyqt_reactive.remote_studio import (
    BoundLocalStudioService,
    QtArrayFrameView,
    QtRemoteFormGenWindow,
    UnavailableLocalStudioService,
    decode_transfer_payload_qimage,
    run_remote_formgen_apk,
)


@dataclass(frozen=True)
class _SampleSensorConfig(DeclaredRecord):
    binning: int = 2
    denoise: bool = True


@dataclass(frozen=True)
class _SampleStudioConfig(DeclaredRecord):
    exposure_ms: float = 15.0
    gain: int = 4
    channel_name: str = "DAPI"
    sensor: _SampleSensorConfig = _SampleSensorConfig()


def _ensure_qapp() -> QApplication:
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication(["pytest-pyqt-reactive"])


def _pump_until(predicate, *, timeout_s: float = 3.0) -> bool:
    app = _ensure_qapp()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(predicate())


def _wire_payload(raw: bytes, *, dtype: str, itemsize: int, shape: tuple[int, ...]) -> RemoteStreamTransferPayload:
    return RemoteStreamTransferPayload.from_wire_frame(
        ArrayWireFrame(
            header=ArrayWireHeader(shape=shape, dtype=dtype, itemsize=itemsize),
            payload=raw,
        )
    )


def _sample_profile(*, host: str = "100.64.0.10", port: int = 19450, expires_at: float) -> UiConnectionProfile:
    return UiConnectionProfile(
        endpoint=HttpsEndpoint.from_url_text(f"https://{host}:{port}{DEFAULT_RPC_PATH}"),
        credential=UiCredential(
            grant_id="grant01",
            namespace="openhcs-test",
            expires_at=expires_at,
            token=BearerSecret("secret-token-value-1234567890"),
        ),
    )


def test_apk_storage_layout_environment_and_profile_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept_dir = tmp_path / "kept"
    app_dir = kept_dir / "app"
    app_dir.mkdir(parents=True)
    monkeypatch.setenv(ANDROID_APK_APP_DIR_ENV, str(app_dir))

    layout = ApkStorageLayout.current()
    assert layout.app_dir == app_dir.resolve()
    assert layout.kept_dir == kept_dir.resolve()
    assert layout.cacert_path == app_dir.resolve() / "cacert.pem"
    assert layout.bundled_profile_path == app_dir.resolve() / "profile.json"

    saved_env = dict(os.environ)
    try:
        enter_apk_environment_at(layout, prepare_workers=False)
        for speedup in PURE_PYTHON_SPEEDUP_ENV_FLAGS:
            assert os.environ[f"{speedup}_NO_EXTENSIONS"] == "1"
        assert os.environ["HOME"] == str(layout.home_dir)
        assert os.environ["XDG_STATE_HOME"] == str(layout.state_dir)
        assert os.environ["XDG_CONFIG_HOME"] == str(layout.config_dir)
        assert layout.state_dir.is_dir()
        assert layout.config_dir.is_dir()
        assert layout.home_dir.is_dir()
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
    store = HeldUiProfiles(service_namespace="openhcs-test", state_root=layout.state_dir / "profiles")
    empty_outcome = bootstrap_bundled_profile(store, layout, now=1800000000.0)
    assert isinstance(empty_outcome, NoBundledProfile)
    assert empty_outcome.startup_label() == "Offline Preview (Unpaired)"

    expired = _sample_profile(expires_at=1750000000.0)
    layout.bundled_profile_path.write_text(
        FieldCodec.compact(FieldCodec.encode(expired, UiConnectionProfile)),
        encoding="utf-8",
    )
    expired_outcome = bootstrap_bundled_profile(store, layout, now=1800000000.0)
    assert isinstance(expired_outcome, OpenedExpiredBundledProfile)
    assert "100.64.0.10" in expired_outcome.startup_label()
    assert expired_outcome.profile.endpoint.host == "100.64.0.10"

    valid = _sample_profile(host="100.64.0.22", expires_at=1900000000.0)
    layout.bundled_profile_path.write_text(
        FieldCodec.compact(FieldCodec.encode(valid, UiConnectionProfile)),
        encoding="utf-8",
    )
    held_outcome = bootstrap_bundled_profile(store, layout, now=1800000000.0)
    assert isinstance(held_outcome, OpenedHeldProfile)
    assert "100.64.0.22" in held_outcome.startup_label()
    assert held_outcome.profile.endpoint.host == "100.64.0.22"
    if os.name != "nt":
        assert (held_outcome.path.stat().st_mode & 0o777) == 0o600


def test_android_lifecycle_dpi_and_ime_safe_area_watcher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _ensure_qapp()
    orig_rounding = QGuiApplication.highDpiScaleFactorRoundingPolicy()
    orig_surface = QSurfaceFormat.defaultFormat()
    orig_font = QFont(app.font())
    try:
        whole_pixel_ratio()
        configure_surface_format()
        px_font = QFont(orig_font)
        px_font.setPixelSize(18)
        app.setFont(px_font)
        fonts_in_points()
        assert app.font().pointSizeF() > 0.0
    finally:
        app.setFont(orig_font)
        QSurfaceFormat.setDefaultFormat(orig_surface)
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(orig_rounding)

    states = settled_states(Qt.ApplicationState.ApplicationSuspended)
    assert states[0] == Qt.ApplicationState.ApplicationSuspended
    assert app.applicationState() in states

    log_path = tmp_path / "state" / "android-lifecycle.log"
    record = SessionRecord(log_path, started_at=1800000000.0)
    record.changed(Qt.ApplicationState.ApplicationActive)
    record.ended("closed")
    logged = log_path.read_text(encoding="utf-8")
    assert "started" in logged
    assert "ApplicationActive" in logged

    mem = SuspendedMemory()
    mem.release()

    ime_file = tmp_path / "ime_inset_px"
    ime_file.write_text("360", encoding="ascii")
    monkeypatch.setenv(ANDROID_IME_INSET_FILE_ENV, str(ime_file))

    reading_active = read_ime_inset(2.0)
    assert isinstance(reading_active, ActiveImeInset)
    assert reading_active.bottom_dp == 180

    widget = QWidget()
    watcher = QtAndroidSafeAreaWatcher(widget)
    resting = watcher.compute_safe_area(QMargins(8, 24, 8, 20))
    assert resting.keyboard_visible
    assert resting.margins.bottom() >= 180

    ime_file.write_text("0", encoding="ascii")
    reading_dismissed = read_ime_inset(2.0)
    assert isinstance(reading_dismissed, DismissedImeInset)
    after_dismiss = watcher.compute_safe_area(QMargins(8, 24, 8, 220))
    assert not after_dismiss.keyboard_visible
    assert after_dismiss.margins.bottom() == 20

    resynced = watcher.resync()
    assert widget.contentsMargins().top() == resynced.margins.top()


def test_zero_numpy_qimage_transfer_payload_and_frame_view() -> None:
    _ensure_qapp()

    u8_gray = _wire_payload(
        bytes(range(48)),
        dtype="uint8",
        itemsize=1,
        shape=(6, 8),
    )
    img_gray = decode_transfer_payload_qimage(u8_gray)
    assert img_gray.width() == 8
    assert img_gray.height() == 6
    assert img_gray.format() == QImage.Format.Format_Grayscale8

    rgb_bytes = bytes((idx * 17) % 256 for idx in range(4 * 5 * 3))
    u8_rgb = _wire_payload(
        rgb_bytes,
        dtype="uint8",
        itemsize=1,
        shape=(4, 5, 3),
    )
    img_rgb = decode_transfer_payload_qimage(u8_rgb)
    assert img_rgb.width() == 5
    assert img_rgb.height() == 4
    assert img_rgb.format() == QImage.Format.Format_RGB888

    # 3D Z-stack uint16: slice 0 all zeros, slice 1 all 1000, slice 2 all 60000
    plane_0 = struct.pack("<12H", *([0] * 12))
    plane_1 = struct.pack("<12H", *([1000] * 12))
    plane_2 = struct.pack("<12H", *([60000] * 12))
    u16_stack = _wire_payload(
        plane_0 + plane_1 + plane_2,
        dtype="<u2",
        itemsize=2,
        shape=(3, 3, 4),
    )
    mid_img = decode_transfer_payload_qimage(u16_stack, z_slice=-1)
    assert mid_img.width() == 4
    assert mid_img.height() == 3
    assert mid_img.format() == QImage.Format.Format_Grayscale16

    f32_bytes = struct.pack("<4f", -1.0, 0.0, 1.0, 3.0)
    f32_payload = _wire_payload(
        f32_bytes,
        dtype="<f4",
        itemsize=4,
        shape=(2, 2),
    )
    f32_img = decode_transfer_payload_qimage(f32_payload)
    assert f32_img.pixelColor(0, 0).red() == 0
    assert f32_img.pixelColor(1, 1).red() == 255

    parent = QWidget()
    view = QtArrayFrameView(parent)
    batch = StudioFrameBatchResult(
        revision=3,
        run_id="run-7",
        step_label="site-1",
        channels=(
            StudioChannelFrame(channel="DAPI", transfer=u8_gray),
            StudioChannelFrame(channel="RGB", transfer=u8_rgb),
        ),
    )
    view.apply_frame_batch(batch)
    assert view.channel_names == ("DAPI", "RGB")
    assert view.current_image.width() == 8
    view.channel_selector.setCurrentText("RGB")
    assert view.current_image.width() == 5
    rendered = view.grab()
    assert not rendered.isNull()


def test_qt_remote_formgen_window_bidirectional_sync_live_push_and_offline_preview(
    tmp_path: Path,
) -> None:
    _ensure_qapp()

    def on_start(
        config: _SampleStudioConfig,
        svc: FormGenRemoteService[_SampleStudioConfig],
        run_label: str,
    ) -> StudioRunStatusResult:
        payload = _wire_payload(
            bytes(range(24)),
            dtype="uint8",
            itemsize=1,
            shape=(4, 6),
        )
        svc.publish_transfer_channels({config.channel_name: payload}, run_id=run_label, step_label="frame-0")
        return StudioRunStatusResult(
            revision=1,
            phase=StudioRunPhase.RUNNING,
            run_id=run_label,
            progress_fraction=0.5,
            status_line=f"capturing@{config.exposure_ms}ms",
        )

    def on_cancel(run_id: str, svc: FormGenRemoteService[_SampleStudioConfig]) -> StudioRunStatusResult:
        del svc
        return StudioRunStatusResult(
            revision=2,
            phase=StudioRunPhase.CANCELLED,
            run_id=run_id,
            progress_fraction=0.5,
            status_line="cancelled",
        )

    service = FormGenRemoteService(
        _SampleStudioConfig(),
        title="Sample Microscopy Studio",
        run_controller=CallableStudioRunController(start_fn=on_start, cancel_fn=on_cancel),
    )

    kept_dir = tmp_path / "desktop_kept"
    app_dir = kept_dir / "app"
    app_dir.mkdir(parents=True)
    layout = ApkStorageLayout.for_app_dir(app_dir)
    store = HeldUiProfiles(service_namespace="sample-studio", state_root=kept_dir / "profiles")
    assert callable(run_remote_formgen_apk)

    window = QtRemoteFormGenWindow.from_apk_bootstrap(
        _SampleStudioConfig,
        _SampleStudioConfig,
        app_title="Sample Microscopy Studio",
        service_namespace="sample-studio",
        layout=layout,
        profile_store=store,
        local_service=BoundLocalStudioService(factory=lambda: service),
        subscribe_observations=True,
    )
    try:
        assert window.active_host_label == "This machine"
        assert window.object_state.get_current_values()["exposure_ms"] == 15.0

        # 1. Local ObjectState edit syncs immediately to FormGenRemoteService
        window.object_state.update_parameter("exposure_ms", 42.5)
        assert service.current_config().exposure_ms == 42.5
        assert "42.5" in window.source_editor.toPlainText()

        # 2. Server-side external mutation & streamed frame push live to Qt without polling
        service.handle_mutate_fields(StudioMutateFieldsRequest(updates={"gain": 12}))
        pushed_frame = _wire_payload(
            bytes(range(30)),
            dtype="uint8",
            itemsize=1,
            shape=(5, 6),
        )
        service.publish_transfer_channels({"GFP": pushed_frame}, run_id="push-1", step_label="live")

        assert _pump_until(lambda: window.object_state.get_current_values()["gain"] == 12)
        assert _pump_until(lambda: "GFP" in window.frame_view.channel_names)
        assert window.frame_view.current_image.width() == 6

        # 3. Start run controller -> updates status and streams configured channel
        run_res = window.start_remote_run()
        assert run_res.phase == StudioRunPhase.RUNNING
        assert "capturing@42.5ms" in window.status_label.text()
    finally:
        window.close()

    # 4. Android first-boot thin-client mode (NoBundledProfile + UnavailableLocalStudioService)
    #    must open gracefully in Offline Preview with QtHostSwitcher shown inline (no crash!).
    thin_kept = tmp_path / "android_kept"
    thin_app = thin_kept / "app"
    thin_app.mkdir(parents=True)
    thin_store = HeldUiProfiles(service_namespace="android-thin", state_root=thin_kept / "profiles")
    thin_window = QtRemoteFormGenWindow.from_apk_bootstrap(
        _SampleStudioConfig,
        _SampleStudioConfig,
        app_title="Android Thin Studio",
        service_namespace="android-thin",
        layout=ApkStorageLayout.for_app_dir(thin_app),
        profile_store=thin_store,
        local_service=UnavailableLocalStudioService(),
        subscribe_observations=False,
    )
    try:
        assert "Offline Preview" in thin_window.active_host_label
        assert not thin_window.host_switcher.isHidden()
        assert "No remote host paired" in thin_window.status_label.text()
    finally:
        thin_window.close()


def test_android_bionic_subprocess_probe_blocks_heavy_extensions(tmp_path: Path) -> None:
    probe_code = """
import importlib
import importlib.abc
import sys
from dataclasses import dataclass
from pathlib import Path

BLOCKED = frozenset({
    "_posixshmem",
    "_multiprocessing",
    "zmq",
    "psutil",
    "portalocker",
    "numpy",
    "vispy",
    "torch",
})

for mod_name in tuple(sys.modules):
    if mod_name in BLOCKED or mod_name.split(".")[0] in BLOCKED:
        sys.modules.pop(mod_name, None)

class _AndroidBlocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        top = fullname.split(".")[0]
        if fullname in BLOCKED or top in BLOCKED:
            raise ModuleNotFoundError(f"Blocked on Android Bionic: {fullname}", name=fullname)
        return None

sys.meta_path.insert(0, _AndroidBlocker())

from PySide6.QtWidgets import QApplication
from python_introspect.nominal import DeclaredRecord, FieldCodec
from zmqruntime.remote_access import HeldUiProfiles
from arraybridge.wire_frame import ArrayWireFrame, ArrayWireHeader
from zmqruntime.transfer import RemoteStreamTransferPayload
from pyqt_reactive.android import ApkStorageLayout, prepare_android_qt_pre_app, prepare_android_qt_post_app
from pyqt_reactive.remote_studio import QtRemoteFormGenWindow, UnavailableLocalStudioService

@dataclass(frozen=True)
class _ThinCfg(DeclaredRecord):
    lr: float = 1e-3
    epochs: int = 5

prepare_android_qt_pre_app()
app = QApplication(["android-probe"])
prepare_android_qt_post_app()

root = Path(sys.argv[1])
app_dir = root / "app"
app_dir.mkdir(parents=True, exist_ok=True)
store = HeldUiProfiles(service_namespace="probe", state_root=root / "profiles")
win = QtRemoteFormGenWindow.from_apk_bootstrap(
    _ThinCfg,
    _ThinCfg,
    app_title="Android Probe",
    service_namespace="probe",
    layout=ApkStorageLayout.for_app_dir(app_dir),
    profile_store=store,
    local_service=UnavailableLocalStudioService(),
    subscribe_observations=False,
)
img = win.frame_view.display_payload(
    "ch0",
    RemoteStreamTransferPayload.from_wire_frame(
        ArrayWireFrame(
            header=ArrayWireHeader(shape=(4, 4), dtype="uint8", itemsize=1),
            payload=bytes(range(16)),
        )
    ),
)
assert img.width() == 4 and img.height() == 4
win.close()

leaked = [m for m in sys.modules if m in BLOCKED or m.split(".")[0] in BLOCKED]
assert not leaked, f"Leaked blocked modules: {leaked}"
print("ANDROID_QT_PROBE_OK")
"""
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", probe_code, str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, f"STDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
    assert "ANDROID_QT_PROBE_OK" in completed.stdout
