"""Unified zero-``numpy`` ``QtArrayFrameView``, live-push ``QtRemoteFormGenWindow``, and ``run_remote_formgen_apk``.

Mounts the real ``DeclaredForm`` over ``ObjectState`` locally or against any remote
``FormGenRemoteService`` (via ``HeldUiProfiles`` + ``QtHostSwitcher``), subscribes to
view-scoped push updates (``studio.form``, ``studio.run``, ``studio.frames``) without
polling, handles first-boot Android offline preview gracefully, and decodes streamed
``TransferPayload`` ND-array frames directly into ``QImage`` without ``numpy``.
"""

from __future__ import annotations

import array
import asyncio
import math
import struct
import sys
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

from formbridge.remote_host import (
    DiscoveryUnanswered,
    HeldHostRow,
    HostChoiceRow,
    LocalHostRow,
    PeersFoundAnswer,
)
from formbridge.remote_studio import (
    FormGenRemoteClient,
    FormGenRemoteService,
    StudioChannelFrame,
    StudioFormObservationView,
    StudioFormStateResult,
    StudioFrameBatchResult,
    StudioFramesObservationView,
    StudioRunObservationView,
    StudioRunStatusResult,
    UnpairedStudioPlaceholder,
    synthesize_schema_config,
)
from metaclass_registry.mro_dispatch import MroDispatch, handles
from objectstate import ObjectState, set_base_config_type
from objectstate.config import get_base_config_type
from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QImage, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from pyqt_reactive.widgets.layout_metrics import UiGap
from pyqt_reactive.widgets.scrolled_page import QtScrolledPage
from python_introspect.nominal import DeclaredRecord, FieldCodec, JsonValue
from zmqruntime.remote_access import (
    ConnectionDroppedError,
    DiscoveredPeer,
    HeldUiProfiles,
    InMemoryObservationBackend,
    LocalServiceAccess,
    ObservationProcess,
    ObservationServiceResult,
    ObserverDiedError,
    ObserverRetiredError,
    ObserveViewsRequest,
    PeerServiceDiscovery,
    ProcessRemoteServiceAccess,
    RemoteCallFailedError,
    RemoteServiceAccess,
    RemoteServiceFailed,
    RevisionObservedResult,
    ServiceAccess,
    ServiceHTTPError,
    UiConnectionProfile,
)
from zmqruntime.transfer import TransferPayload

from pyqt_reactive.android.finger_scrolling import FingerScrollGesture, FingerScrolling
from pyqt_reactive.android.glyph_fonts import install_glyph_fonts
from pyqt_reactive.android.runtime import (
    ApkStorageLayout,
    BundledProfileBootstrap,
    NoBundledProfile,
    OpenedExpiredBundledProfile,
    OpenedHeldProfile,
    SuspendedMemory,
    bootstrap_bundled_profile,
    prepare_android_qt_post_app,
    prepare_android_qt_pre_app,
    settled_states,
)
from pyqt_reactive.android.safe_area import QtAndroidSafeAreaWatcher
from pyqt_reactive.forms.declared_form import DeclaredForm
from pyqt_reactive.theming import ColorScheme
from pyqt_reactive.widgets.shared.remote_host_switcher import (
    QtHostPickerHost,
    QtHostSwitcher,
)

_ConfigT = TypeVar("_ConfigT", bound=DeclaredRecord)

FORM_VIEW_KEY: str = str(StudioFormObservationView.selection_key() or "studio.form")
RUN_VIEW_KEY: str = str(StudioRunObservationView.selection_key() or "studio.run")
FRAMES_VIEW_KEY: str = str(StudioFramesObservationView.selection_key() or "studio.frames")
STUDIO_OBSERVATION_VIEWS: tuple[str, ...] = (FORM_VIEW_KEY, RUN_VIEW_KEY, FRAMES_VIEW_KEY)


def _extract_2d_plane(
    raw: bytes,
    shape: tuple[int, ...],
    itemsize: int,
    *,
    z_slice: int = -1,
) -> tuple[int, int, int, memoryview]:
    """Resolve ``(height, width, channels, plane_bytes)`` from arbitrary ND ``shape``."""
    if len(shape) < 2:
        raise ValueError(f"TransferPayload requires at least 2 spatial dimensions, got {shape}")
    is_color_plane = len(shape) >= 3 and (
        shape[-1] == 1
        or (itemsize == 1 and shape[-1] in (3, 4))
        or (len(shape) >= 4 and shape[-1] in (3, 4))
    )
    if is_color_plane:
        height, width, channels = shape[-3], shape[-2], shape[-1]
        leading = shape[:-3]
    else:
        height, width, channels = shape[-2], shape[-1], 1
        leading = shape[:-2]
    plane_elems = height * width * channels
    plane_nbytes = plane_elems * itemsize
    total_planes = math.prod(leading) if leading else 1
    if len(raw) < total_planes * plane_nbytes:
        raise ValueError(
            f"TransferPayload byte count {len(raw)} smaller than {shape} * {itemsize}"
        )
    chosen = total_planes // 2 if z_slice < 0 else min(z_slice, total_planes - 1)
    start = chosen * plane_nbytes
    return (height, width, channels, memoryview(raw)[start : start + plane_nbytes])


def _normalize_floats_to_u8(values: tuple[float, ...] | array.array[float]) -> bytes:
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return bytes(len(values))
    lo = min(finite)
    hi = max(finite)
    span = hi - lo
    if span <= 0.0:
        fill = 0 if lo <= 0.0 else 255
        return bytes([fill]) * len(values)
    scale = 255.0 / span
    out = bytearray(len(values))
    for idx, val in enumerate(values):
        if math.isfinite(val):
            clamped = int(round((val - lo) * scale))
            out[idx] = 0 if clamped < 0 else (255 if clamped > 255 else clamped)
    return bytes(out)


def _decode_u8_image(height: int, width: int, channels: int, plane: bytes) -> QImage:
    if channels == 1:
        return QImage(plane, width, height, width, QImage.Format.Format_Grayscale8).copy()
    if channels == 3:
        return QImage(plane, width, height, width * 3, QImage.Format.Format_RGB888).copy()
    return QImage(plane, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def decode_transfer_payload_qimage(
    payload: TransferPayload,
    *,
    z_slice: int = -1,
) -> QImage:
    """Decode a ``TransferPayload`` directly into an owned ``QImage`` with zero ``numpy``."""
    shape = payload.shape_tuple()
    dtype = payload.dtype_str().strip()
    raw = payload.raw_bytes()

    if dtype in ("|u1", "u1", "uint8", "<u1", ">u1"):
        height, width, channels, view = _extract_2d_plane(raw, shape, 1, z_slice=z_slice)
        return _decode_u8_image(height, width, channels, bytes(view))

    if dtype in ("<u2", "u2", "uint16", ">u2"):
        height, width, channels, view = _extract_2d_plane(raw, shape, 2, z_slice=z_slice)
        big_endian = dtype.startswith(">")
        if channels == 1 and not big_endian:
            return QImage(
                bytes(view),
                width,
                height,
                width * 2,
                QImage.Format.Format_Grayscale16,
            ).copy()
        count = height * width * channels
        fmt = f"{'>' if big_endian else '<'}{count}H"
        samples = struct.unpack(fmt, view)
        hi = max(samples) if samples else 0
        if hi == 0:
            return _decode_u8_image(height, width, channels, bytes(count))
        scaled = bytes(min(255, (val * 255) // hi) for val in samples)
        return _decode_u8_image(height, width, channels, scaled)

    if dtype in ("<f4", "f4", "float32", ">f4"):
        height, width, channels, view = _extract_2d_plane(raw, shape, 4, z_slice=z_slice)
        count = height * width * channels
        fmt = f"{'>' if dtype.startswith('>') else '<'}{count}f"
        floats = struct.unpack(fmt, view)
        return _decode_u8_image(height, width, channels, _normalize_floats_to_u8(floats))

    if dtype in ("<f8", "f8", "float64", ">f8"):
        height, width, channels, view = _extract_2d_plane(raw, shape, 8, z_slice=z_slice)
        count = height * width * channels
        fmt = f"{'>' if dtype.startswith('>') else '<'}{count}d"
        doubles = struct.unpack(fmt, view)
        return _decode_u8_image(height, width, channels, _normalize_floats_to_u8(doubles))

    raise ValueError(f"Unsupported thin-client QImage TransferPayload dtype: {dtype!r}")


class _ImageCanvas(QWidget):
    """Aspect-ratio-preserving ``QPainter`` surface rendering an owned ``QImage``."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._image = QImage()
        self.setMinimumSize(160, 120)

    @property
    def current_image(self) -> QImage:
        return self._image

    def set_image(self, image: QImage) -> None:
        self._image = image
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._image.isNull():
            return
        avail_w = float(max(1, self.width()))
        avail_h = float(max(1, self.height()))
        img_w = float(max(1, self._image.width()))
        img_h = float(max(1, self._image.height()))
        scale = min(avail_w / img_w, avail_h / img_h)
        draw_w = img_w * scale
        draw_h = img_h * scale
        left = (avail_w - draw_w) * 0.5
        top = (avail_h - draw_h) * 0.5
        painter.drawImage(QRectF(left, top, draw_w, draw_h), self._image)


class QtArrayFrameView(QWidget):
    """Zero-``numpy`` multi-channel ``StudioFrameBatchResult`` viewer widget."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._frames: dict[str, StudioChannelFrame] = {}
        self._batch_revision: int = 0
        self._z_slice: int = -1

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        header = QHBoxLayout()
        self.channel_selector = QComboBox(self)
        self.channel_selector.currentTextChanged.connect(self._render_selected_channel)
        self.meta_label = QLabel("No frames streamed", self)
        header.addWidget(self.channel_selector)
        header.addWidget(self.meta_label, 1)
        layout.addLayout(header)

        self._canvas = _ImageCanvas(self)
        layout.addWidget(self._canvas, 1)

    @property
    def current_image(self) -> QImage:
        return self._canvas.current_image

    @property
    def channel_names(self) -> tuple[str, ...]:
        return tuple(self._frames)

    def display_payload(
        self,
        channel: str,
        payload: TransferPayload,
        *,
        z_slice: int = -1,
    ) -> QImage:
        """Decode and display one ``TransferPayload`` immediately."""
        self._z_slice = z_slice
        image = decode_transfer_payload_qimage(payload, z_slice=z_slice)
        self._canvas.set_image(image)
        self.meta_label.setText(
            f"{channel}: shape={payload.shape_tuple()} dtype={payload.dtype_str()}"
        )
        return image

    def apply_frame_batch(self, batch: StudioFrameBatchResult, *, z_slice: int = -1) -> None:
        """Update available channels from ``batch`` and render the active channel."""
        self._z_slice = z_slice
        self._batch_revision = batch.revision
        previous = self.channel_selector.currentText()
        self._frames = {frame.channel: frame for frame in batch.channels}
        self.channel_selector.blockSignals(True)
        self.channel_selector.clear()
        for name in self._frames:
            self.channel_selector.addItem(name)
        if previous in self._frames:
            self.channel_selector.setCurrentText(previous)
        self.channel_selector.blockSignals(False)
        active = self.channel_selector.currentText()
        if active in self._frames:
            self._render_selected_channel(active)

    def _render_selected_channel(self, channel: str) -> None:
        if channel not in self._frames:
            return
        entry = self._frames[channel]
        image = decode_transfer_payload_qimage(entry.transfer, z_slice=self._z_slice)
        self._canvas.set_image(image)
        self.meta_label.setText(
            f"{channel} (rev {self._batch_revision}): "
            f"shape={entry.transfer.shape_tuple()} dtype={entry.transfer.dtype_str()}"
        )


class LocalFormGenServiceAccess(LocalServiceAccess):
    """In-process ``LocalServiceAccess`` retaining typed ``InMemoryObservationBackend`` push streaming."""

    def __init__(self, service: FormGenRemoteService[DeclaredRecord]) -> None:
        super().__init__(service.dispatch_request)
        self.observation_backend: InMemoryObservationBackend = service


def _build_offline_preview_access(
    app_title: str,
    service_namespace: str,
    default_config: DeclaredRecord,
) -> LocalFormGenServiceAccess:
    preview_service: FormGenRemoteService[DeclaredRecord] = FormGenRemoteService(
        default_config,
        title=app_title,
        scope_id=f"{service_namespace}_offline_preview",
    )
    return LocalFormGenServiceAccess(preview_service)


class LocalStudioServiceFactory(ABC, Generic[_ConfigT]):
    """Nominal strategy supplying an optional local in-process ``FormGenRemoteService``."""

    @abstractmethod
    def offered_choices(
        self,
        local_row: LocalHostRow,
        held_rows: tuple[HeldHostRow, ...],
    ) -> tuple[HostChoiceRow, ...]:
        """Return host-picker rows applicable to this device."""

    @abstractmethod
    def activate_on_window(self, window: QtRemoteFormGenWindow[_ConfigT]) -> None:
        """Switch ``window`` onto local compute or surface a thin-client warning."""

    @abstractmethod
    def resolve_unpaired_target(
        self,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], _ConfigT],
    ) -> tuple[ServiceAccess, str, bool, str]:
        """Resolve ``(access, host_label, open_switcher, notice)`` when no remote host is paired."""


@dataclass(frozen=True)
class UnavailableLocalStudioService(LocalStudioServiceFactory[_ConfigT]):
    """Android thin-client mode where compute runs exclusively on remote hosts."""

    reason: str = "Local compute is unavailable on this thin client; pick a remote server."

    def offered_choices(
        self,
        local_row: LocalHostRow,
        held_rows: tuple[HeldHostRow, ...],
    ) -> tuple[HostChoiceRow, ...]:
        del local_row
        return held_rows

    def activate_on_window(self, window: QtRemoteFormGenWindow[_ConfigT]) -> None:
        window.show_host_warning(self.reason)

    def resolve_unpaired_target(
        self,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], _ConfigT],
    ) -> tuple[ServiceAccess, str, bool, str]:
        return (
            _build_offline_preview_access(
                app_title,
                service_namespace,
                default_config_factory(),
            ),
            "Offline Preview (Unpaired)",
            True,
            "No remote host paired yet — select a discovered host or paste a profile.",
        )


@dataclass(frozen=True)
class BoundLocalStudioService(LocalStudioServiceFactory[_ConfigT]):
    """Desktop dual-mode factory constructing an in-process ``FormGenRemoteService``."""

    factory: Callable[[], FormGenRemoteService[_ConfigT]]

    def build_local_access(self) -> ServiceAccess:
        service: FormGenRemoteService[DeclaredRecord] = self.factory()
        return LocalFormGenServiceAccess(service)

    def offered_choices(
        self,
        local_row: LocalHostRow,
        held_rows: tuple[HeldHostRow, ...],
    ) -> tuple[HostChoiceRow, ...]:
        return (local_row, *held_rows)

    def activate_on_window(self, window: QtRemoteFormGenWindow[_ConfigT]) -> None:
        window.rebind_access(self.build_local_access(), label=window.local_host_title)

    def resolve_unpaired_target(
        self,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], _ConfigT],
    ) -> tuple[ServiceAccess, str, bool, str]:
        del app_title, service_namespace, default_config_factory
        return (self.build_local_access(), "This machine", False, "")


class _QtObservationRelay(QObject):
    """Thread-safe Qt signal relay marshaling background push frames onto the GUI thread."""

    revision_pushed = Signal(object)
    stream_failed = Signal(str)

    def emit_result(self, result: ObservationServiceResult) -> None:
        self.revision_pushed.emit(result)

    def emit_failure(self, message: str) -> None:
        self.stream_failed.emit(message)


class _ObservationSubscription(ABC):
    """Active or inactive push-observation subscription attached to a ``QtRemoteFormGenWindow``."""

    @abstractmethod
    def close(self) -> None:
        """Stop background observation streaming and release transport resources."""


class _InactiveObservationSubscription(_ObservationSubscription):
    def close(self) -> None:
        return None


class _AsyncLoopObservationSubscription(_ObservationSubscription):
    """Dedicated daemon event-loop thread driving an async push-observation coroutine."""

    def __init__(self, runner: Callable[[asyncio.Event], Awaitable[None]]) -> None:
        self._runner = runner
        self._loop = asyncio.new_event_loop()
        self._stop_event = asyncio.Event()
        self._loop_ready = threading.Event()
        self._thread = threading.Thread(
            target=self._thread_main,
            name="pyqt-reactive-studio-observe",
            daemon=True,
        )
        self._thread.start()
        self._loop_ready.wait(timeout=2.0)

    def _thread_main(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.call_soon(self._loop_ready.set)
        try:
            self._loop.run_until_complete(self._runner(self._stop_event))
        finally:
            self._loop.close()

    def close(self) -> None:
        if self._loop.is_running():
            try:
                self._loop.call_soon_threadsafe(self._stop_event.set)
            except RuntimeError:
                pass
        self._thread.join(timeout=2.0)


def _deliver_changed_views(
    backend: InMemoryObservationBackend,
    delivered_tokens: dict[str, int],
    relay: _QtObservationRelay,
) -> None:
    rev = backend.current_revision()
    for view_key in STUDIO_OBSERVATION_VIEWS:
        token = rev.view_tokens.get(view_key, 0)
        if token > delivered_tokens.get(view_key, 0) and view_key in rev.snapshots:
            delivered_tokens[view_key] = token
            relay.emit_result(
                RevisionObservedResult(
                    view_key=view_key,
                    sequence=token,
                    payload=rev.snapshots[view_key],
                )
            )


def _subscribe_in_memory_backend(
    backend: InMemoryObservationBackend,
    relay: _QtObservationRelay,
) -> _ObservationSubscription:
    async def run_local_watch(stop_event: asyncio.Event) -> None:
        delivered_tokens: dict[str, int] = dict(backend.current_revision().view_tokens)

        async def drain_watcher() -> None:
            async for _seq in backend.watch_changes():
                _deliver_changed_views(backend, delivered_tokens, relay)

        watcher_task = asyncio.create_task(drain_watcher())
        try:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=0.025)
                except TimeoutError:
                    _deliver_changed_views(backend, delivered_tokens, relay)
        finally:
            watcher_task.cancel()
            try:
                await watcher_task
            except asyncio.CancelledError:
                pass

    return _AsyncLoopObservationSubscription(run_local_watch)


def _subscribe_remote_observation(
    source: RemoteServiceAccess,
    relay: _QtObservationRelay,
) -> _ObservationSubscription:
    async def run_remote_watch(stop_event: asyncio.Event) -> None:
        async def on_observed(item: ObservationServiceResult) -> None:
            relay.emit_result(item)

        def on_failed(exc: Exception) -> None:
            if not stop_event.is_set():
                relay.emit_failure(str(exc))

        try:
            obs = ObservationProcess(source)
            async with obs:
                obs.start_receiving(observed=on_observed, failed=on_failed)
                obs.request(ObserveViewsRequest(views=STUDIO_OBSERVATION_VIEWS))
                await stop_event.wait()
        except (
            ConnectionDroppedError,
            ObserverDiedError,
            ObserverRetiredError,
            RemoteServiceFailed,
            ServiceHTTPError,
            OSError,
        ) as exc:
            on_failed(exc)

    return _AsyncLoopObservationSubscription(run_remote_watch)


class _AccessCloser(MroDispatch):
    """Nominal ``MroDispatch`` releasing ``ServiceAccess`` worker pools without ``hasattr``."""

    @handles(ServiceAccess)
    def close_generic(self, access: ServiceAccess) -> None:
        del access

    @handles(ProcessRemoteServiceAccess)
    def close_process_remote(self, access: ProcessRemoteServiceAccess) -> None:
        access.close()


class _AccessObserver(MroDispatch):
    """Nominal ``MroDispatch`` starting live view-scoped push observations for ``ServiceAccess``."""

    @handles(ServiceAccess)
    def subscribe_generic(
        self,
        access: ServiceAccess,
        relay: _QtObservationRelay,
    ) -> _ObservationSubscription:
        del access, relay
        return _InactiveObservationSubscription()

    @handles(LocalFormGenServiceAccess)
    def subscribe_local(
        self,
        access: LocalFormGenServiceAccess,
        relay: _QtObservationRelay,
    ) -> _ObservationSubscription:
        return _subscribe_in_memory_backend(access.observation_backend, relay)

    @handles(RemoteServiceAccess)
    def subscribe_remote(
        self,
        access: RemoteServiceAccess,
        relay: _QtObservationRelay,
    ) -> _ObservationSubscription:
        return _subscribe_remote_observation(access, relay)


class _PushedResultHandler(MroDispatch):
    """Nominal ``MroDispatch`` applying pushed ``ObservationServiceResult`` records on the Qt thread."""

    @handles(ObservationServiceResult)
    def ignore_other(
        self,
        item: ObservationServiceResult,
        window: QtRemoteFormGenWindow[DeclaredRecord],
    ) -> None:
        del item, window

    @handles(RevisionObservedResult)
    def apply_revision(
        self,
        item: RevisionObservedResult,
        window: QtRemoteFormGenWindow[DeclaredRecord],
    ) -> None:
        window.apply_pushed_view(item.view_key, item.payload)


_ACCESS_CLOSER = _AccessCloser()
_ACCESS_OBSERVER = _AccessObserver()
_PUSHED_RESULT_HANDLER = _PushedResultHandler()


def close_service_access(access: ServiceAccess) -> None:
    """Close ``access`` nominally via ``MroDispatch``."""
    handler = _AccessCloser.handler_for(type(access))
    handler(_ACCESS_CLOSER, access)


def _resolve_state_field_type(state: ObjectState, path: str, raw_value: object) -> object:
    owner_type = state.type_for_path(path)
    leaf_name = path.rsplit(".", 1)[-1]
    for candidate_name, annotation in FieldCodec.field_types(owner_type):
        if candidate_name == leaf_name:
            return annotation
    return type(raw_value)


class _HostChoiceOpener(MroDispatch):
    """Nominal ``MroDispatch`` routing ``LocalHostRow`` vs ``HeldHostRow`` selection."""

    @handles(LocalHostRow)
    def open_local(
        self,
        choice: LocalHostRow,
        window: QtRemoteFormGenWindow[DeclaredRecord],
    ) -> None:
        del choice
        window.switch_to_local_host()

    @handles(HeldHostRow)
    def open_held(
        self,
        choice: HeldHostRow,
        window: QtRemoteFormGenWindow[DeclaredRecord],
    ) -> None:
        window.connect_to_profile(choice.profile, label=choice.default_label)


class _BootstrapTargetResolver(MroDispatch):
    """Nominal ``MroDispatch`` turning ``BundledProfileBootstrap`` into ``(access, label, open_switcher, notice)``."""

    @handles(NoBundledProfile)
    def resolve_unpaired(
        self,
        outcome: NoBundledProfile,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], DeclaredRecord],
        local_service: LocalStudioServiceFactory[DeclaredRecord],
    ) -> tuple[ServiceAccess, str, bool, str]:
        del outcome
        return local_service.resolve_unpaired_target(
            app_title,
            service_namespace,
            default_config_factory,
        )

    @handles(OpenedHeldProfile)
    def resolve_held(
        self,
        outcome: OpenedHeldProfile,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], DeclaredRecord],
        local_service: LocalStudioServiceFactory[DeclaredRecord],
    ) -> tuple[ServiceAccess, str, bool, str]:
        del local_service
        label = outcome.startup_label()
        remote_access = ProcessRemoteServiceAccess.from_profile(outcome.profile)
        try:
            FormGenRemoteClient(remote_access).get_form(include_source=False)
        except (
            ConnectionDroppedError,
            RemoteCallFailedError,
            RemoteServiceFailed,
            ServiceHTTPError,
            OSError,
        ) as exc:
            close_service_access(remote_access)
            return (
                _build_offline_preview_access(
                    app_title,
                    service_namespace,
                    default_config_factory(),
                ),
                "Offline Preview (Unreachable)",
                True,
                f"Could not reach {label} ({exc}) — choose or paste a host.",
            )
        return (remote_access, label, False, "")

    @handles(OpenedExpiredBundledProfile)
    def resolve_expired(
        self,
        outcome: OpenedExpiredBundledProfile,
        app_title: str,
        service_namespace: str,
        default_config_factory: Callable[[], DeclaredRecord],
        local_service: LocalStudioServiceFactory[DeclaredRecord],
    ) -> tuple[ServiceAccess, str, bool, str]:
        del local_service
        label = outcome.startup_label()
        return (
            _build_offline_preview_access(
                app_title,
                service_namespace,
                default_config_factory(),
            ),
            "Offline Preview (Expired)",
            True,
            f"Bundled profile for {label} has expired — refresh or paste a new profile.",
        )


_HOST_CHOICE_OPENER = _HostChoiceOpener()
_BOOTSTRAP_TARGET_RESOLVER = _BootstrapTargetResolver()


class QtRemoteFormGenWindow(QtHostPickerHost, QMainWindow, Generic[_ConfigT]):
    """Unified Qt desktop & Android thin-client window driving ``DeclaredForm`` + live push streaming."""

    def __init__(
        self,
        config_type: type[_ConfigT] | None,
        access: ServiceAccess,
        *,
        profile_store: HeldUiProfiles,
        color_scheme: ColorScheme = ColorScheme(),
        window_title: str = "FormGen Studio",
        peer_discoveries: tuple[PeerServiceDiscovery, ...] = (),
        local_service: LocalStudioServiceFactory[_ConfigT] = UnavailableLocalStudioService(),
        host_label: str = "Connected Host",
        subscribe_observations: bool = True,
        open_switcher_on_start: bool = False,
        startup_notice: str = "",
    ) -> None:
        super().__init__()
        self._schema_driven = config_type is None
        self._schema_field_paths: dict[str, str] = {}
        self._profile_store = profile_store
        self._color_scheme = color_scheme
        self._peer_discoveries = peer_discoveries
        self._local_service = local_service
        self._applying_remote_snapshot = False
        self._active_host_label = host_label
        self._subscribe_observations = subscribe_observations

        self.setWindowTitle(window_title)
        self._client = FormGenRemoteClient(access)
        if config_type is None:
            initial_snapshot = self._client.get_form(include_source=True)
            dyn_cls, dyn_inst, self._schema_field_paths = synthesize_schema_config(initial_snapshot)
            self._config_type: type[DeclaredRecord] = dyn_cls
            try:
                get_base_config_type()
            except RuntimeError:
                set_base_config_type(DeclaredRecord)
            self._object_state = ObjectState(
                dyn_inst,
                scope_id=f"qt_remote_schema_{initial_snapshot.revision}",
            )
        else:
            self._config_type = config_type
            self._object_state, initial_snapshot = self._client.bind_typed_object_state(
                config_type,
                scope_id=f"qt_remote_studio_{config_type.__name__}",
            )
        self._last_form_revision = initial_snapshot.revision

        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(6)

        toolbar = QHBoxLayout()
        self.host_button = QPushButton(f"Host: {host_label}", central)
        self.host_button.clicked.connect(self.toggle_host_switcher)
        self.run_button = QPushButton("Start Run", central)
        self.run_button.clicked.connect(self.start_remote_run)
        self.cancel_button = QPushButton("Cancel", central)
        self.cancel_button.clicked.connect(self.cancel_remote_run)
        self.reset_button = QPushButton("Reset Defaults", central)
        self.reset_button.clicked.connect(self.reset_to_defaults)
        self.refresh_button = QPushButton("Sync", central)
        self.refresh_button.clicked.connect(self.refresh_from_remote)
        self.status_label = QLabel("Idle", central)

        toolbar.addWidget(self.host_button)
        toolbar.addWidget(self.run_button)
        toolbar.addWidget(self.cancel_button)
        toolbar.addWidget(self.reset_button)
        toolbar.addWidget(self.refresh_button)
        toolbar.addWidget(self.status_label, 1)
        root_layout.addLayout(toolbar)

        self.host_switcher = QtHostSwitcher(self, color_scheme=color_scheme, parent=central)
        self.host_switcher.hide()
        self.register_host_switcher(self.host_switcher)
        root_layout.addWidget(self.host_switcher)

        splitter = QSplitter(Qt.Orientation.Horizontal, central)

        self._form_scroll = QtScrolledPage(splitter)
        self.declared_form = DeclaredForm(self._object_state, color_scheme, self._form_scroll)
        self._form_scroll.column.addWidget(self.declared_form)
        splitter.addWidget(self._form_scroll)

        right_pane = QWidget(splitter)
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(int(UiGap.loose))

        self.frame_view = QtArrayFrameView(right_pane)
        right_layout.addWidget(self.frame_view, 1)

        self.source_editor = QPlainTextEdit(right_pane)
        self.source_editor.setPlainText(initial_snapshot.source_code)
        apply_source_btn = QPushButton("Apply Source", right_pane)
        apply_source_btn.clicked.connect(self._on_apply_source_clicked)
        right_layout.addWidget(self.source_editor)
        right_layout.addWidget(apply_source_btn)
        splitter.addWidget(right_pane)

        root_layout.addWidget(splitter, 1)

        self._relay = _QtObservationRelay(self)
        self._relay.revision_pushed.connect(self._on_pushed_observation)
        self._relay.stream_failed.connect(self._on_observation_stream_failed)
        self._subscription: _ObservationSubscription = _InactiveObservationSubscription()

        self._object_state.on_state_changed(self._on_local_state_changed)
        self.safe_area_watcher = QtAndroidSafeAreaWatcher(central)

        initial_frames = self._client.get_frames()
        if initial_frames.channels:
            self.frame_view.apply_frame_batch(initial_frames)

        if self._subscribe_observations:
            self._start_observation_subscription(access)

        if open_switcher_on_start:
            self.host_switcher.show_switcher()
        if startup_notice:
            self.status_label.setText(startup_notice)
            self.show_host_warning(startup_notice)

    @classmethod
    def from_apk_bootstrap(
        cls,
        config_type: type[_ConfigT] | None,
        default_config_factory: Callable[[], DeclaredRecord],
        *,
        app_title: str,
        service_namespace: str,
        layout: ApkStorageLayout,
        profile_store: HeldUiProfiles,
        color_scheme: ColorScheme = ColorScheme(),
        peer_discoveries: tuple[PeerServiceDiscovery, ...] = (),
        local_service: LocalStudioServiceFactory[_ConfigT] = UnavailableLocalStudioService(),
        subscribe_observations: bool = True,
    ) -> QtRemoteFormGenWindow[_ConfigT]:
        """Construct a ``QtRemoteFormGenWindow`` from persisted/bundled ``HeldUiProfiles`` state."""
        bootstrap: BundledProfileBootstrap = bootstrap_bundled_profile(profile_store, layout)
        resolver = _BootstrapTargetResolver.handler_for(type(bootstrap))
        access, label, open_switcher, notice = resolver(
            _BOOTSTRAP_TARGET_RESOLVER,
            bootstrap,
            app_title,
            service_namespace,
            default_config_factory,
            local_service,
        )
        return cls(
            config_type,
            access,
            profile_store=profile_store,
            color_scheme=color_scheme,
            window_title=app_title,
            peer_discoveries=peer_discoveries,
            local_service=local_service,
            host_label=label,
            subscribe_observations=subscribe_observations,
            open_switcher_on_start=open_switcher,
            startup_notice=notice,
        )

    @property
    def client(self) -> FormGenRemoteClient:
        return self._client

    @property
    def object_state(self) -> ObjectState:
        return self._object_state

    @property
    def active_host_label(self) -> str:
        return self._active_host_label

    def _start_observation_subscription(self, access: ServiceAccess) -> None:
        self._subscription.close()
        if not self._subscribe_observations:
            self._subscription = _InactiveObservationSubscription()
            return
        starter = _AccessObserver.handler_for(type(access))
        sub: _ObservationSubscription = starter(_ACCESS_OBSERVER, access, self._relay)
        self._subscription = sub

    def _on_pushed_observation(self, item: ObservationServiceResult) -> None:
        handler = _PushedResultHandler.handler_for(type(item))
        handler(_PUSHED_RESULT_HANDLER, item, self)

    def _on_observation_stream_failed(self, detail: str) -> None:
        self.status_label.setText(f"Stream interrupted: {detail}")

    def apply_pushed_view(self, view_key: str, payload: JsonValue) -> None:
        """Apply a pushed ``studio.form``, ``studio.run``, or ``studio.frames`` revision snapshot."""
        if view_key == FORM_VIEW_KEY:
            snapshot = FieldCodec.decode(StudioFormStateResult, payload)
            if snapshot.revision > self._last_form_revision:
                self._apply_snapshot_to_local_state(snapshot)
            return
        if view_key == RUN_VIEW_KEY:
            status = FieldCodec.decode(StudioRunStatusResult, payload)
            self.status_label.setText(
                f"{status.phase}: {status.status_line or status.run_id or 'ready'}"
            )
            return
        if view_key == FRAMES_VIEW_KEY:
            batch = FieldCodec.decode(StudioFrameBatchResult, payload)
            if batch.channels:
                self.frame_view.apply_frame_batch(batch)

    def profile_store(self) -> HeldUiProfiles:
        return self._profile_store

    def copy_to_clipboard(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if bool(clipboard):
            clipboard.setText(text)

    def offered_hosts(self, now: float) -> tuple[HostChoiceRow, ...]:
        return self._local_service.offered_choices(
            self.local_host_row(),
            self.held_host_rows(now),
        )

    def toggle_host_switcher(self) -> None:
        if self.host_switcher.isHidden():
            self.host_switcher.show_switcher()
        else:
            self.host_switcher.hide_switcher()

    def discover_hosts(self) -> None:
        if not self._peer_discoveries:
            return
        gathered: list[DiscoveredPeer] = []
        for discovery in self._peer_discoveries:
            try:
                gathered.extend(discovery.discover())
            except OSError as exc:
                self.discovery_answered(DiscoveryUnanswered(reason=str(exc)))
                return
        self.found_peers = tuple(gathered)
        self.discovery_answered(PeersFoundAnswer(found=self.found_peers))

    def open_host(self, choice: HostChoiceRow) -> None:
        handler = _HostChoiceOpener.handler_for(type(choice))
        handler(_HOST_CHOICE_OPENER, choice, self)

    def open_held_profile(self, path: Path) -> None:
        profile = UiConnectionProfile.read(path)
        self.connect_to_profile(profile, label=path.stem)

    def ask_peer_for_profile(self, found: DiscoveredPeer) -> None:
        if not self._peer_discoveries:
            self.show_host_warning("No peer discovery transport is configured.")
            return
        asked = self._peer_discoveries[0].ask_and_hold(found, self.profile_store())
        self.present_asked_peer(asked)

    def switch_to_local_host(self) -> None:
        self._local_service.activate_on_window(self)

    def connect_to_profile(self, profile: UiConnectionProfile, *, label: str = "") -> None:
        resolved_label = label or f"{profile.endpoint.host}:{profile.endpoint.url.port}"
        remote_access = ProcessRemoteServiceAccess.from_profile(profile)
        try:
            self.rebind_access(remote_access, label=resolved_label)
        except (
            ConnectionDroppedError,
            RemoteCallFailedError,
            RemoteServiceFailed,
            ServiceHTTPError,
            OSError,
        ) as exc:
            close_service_access(remote_access)
            self.show_host_warning(f"Could not connect to {resolved_label}: {exc}")

    def rebind_access(self, access: ServiceAccess, *, label: str) -> StudioFormStateResult:
        probe_client = FormGenRemoteClient(access)
        snapshot = probe_client.get_form(include_source=True)
        run_status = probe_client.get_run(include_logs=False)
        frames = probe_client.get_frames()

        self._subscription.close()
        previous = self._client.access
        self._client = probe_client
        self._active_host_label = label
        self.host_button.setText(f"Host: {label}")
        self.hide_active_switchers()
        self._apply_snapshot_to_local_state(snapshot)
        self.status_label.setText(f"{run_status.phase}: {run_status.status_line or 'ready'}")
        if frames.channels:
            self.frame_view.apply_frame_batch(frames)
        self._start_observation_subscription(access)
        close_service_access(previous)
        return snapshot

    def _on_local_state_changed(self, changed_paths: set[str]) -> None:
        if self._applying_remote_snapshot or not changed_paths:
            return
        if self._schema_driven and not self._schema_field_paths:
            return
        updates: dict[str, JsonValue] = {}
        current_values = self._object_state.get_current_values()
        for path in sorted(changed_paths):
            if path not in current_values:
                continue
            remote_path = self._schema_field_paths.get(path, path) if self._schema_driven else path
            raw_val = current_values[path]
            declared_type = _resolve_state_field_type(self._object_state, path, raw_val)
            updates[remote_path] = FieldCodec.encode(raw_val, declared_type)
        if not updates:
            return
        snap = self._client.mutate_fields(updates)
        self._last_form_revision = max(self._last_form_revision, snap.revision)
        self.source_editor.setPlainText(snap.source_code)

    def _rebind_schema_projected_state(self, snapshot: StudioFormStateResult) -> None:
        dyn_cls, dyn_inst, new_paths = synthesize_schema_config(snapshot)
        if set(new_paths.items()) == set(self._schema_field_paths.items()) and type(
            self._object_state.saved_object
        ) is not UnpairedStudioPlaceholder:
            self._applying_remote_snapshot = True
            try:
                for attr_name in new_paths:
                    self._object_state.update_parameter(attr_name, getattr(dyn_inst, attr_name))
            finally:
                self._applying_remote_snapshot = False
            return

        self._object_state.off_state_changed(self._on_local_state_changed)
        self.declared_form.leave_state()
        self._form_scroll.column.removeWidget(self.declared_form)
        self.declared_form.deleteLater()

        self._config_type = dyn_cls
        self._schema_field_paths = new_paths
        self._object_state = ObjectState(
            dyn_inst,
            scope_id=f"qt_remote_schema_{snapshot.revision}_{id(self)}",
        )
        self.declared_form = DeclaredForm(self._object_state, self._color_scheme, self._form_scroll)
        self._form_scroll.column.addWidget(self.declared_form)
        self._object_state.on_state_changed(self._on_local_state_changed)

    def _apply_snapshot_to_local_state(self, snapshot: StudioFormStateResult) -> None:
        self._last_form_revision = max(self._last_form_revision, snapshot.revision)
        if self._schema_driven:
            self._rebind_schema_projected_state(snapshot)
            self.source_editor.setPlainText(snapshot.source_code)
            return
        decoded = self._client.decode_typed_config(self._config_type, snapshot)
        self._applying_remote_snapshot = True
        try:
            for field_name, _annotation in FieldCodec.field_types(self._config_type):
                self._object_state.update_parameter(field_name, getattr(decoded, field_name))
        finally:
            self._applying_remote_snapshot = False
        self.source_editor.setPlainText(snapshot.source_code)

    def refresh_from_remote(self) -> StudioFormStateResult:
        snap = self._client.get_form(include_source=True)
        self._apply_snapshot_to_local_state(snap)
        run_status = self._client.get_run(include_logs=False)
        self.status_label.setText(f"{run_status.phase}: {run_status.status_line or 'ready'}")
        frames = self._client.get_frames()
        if frames.channels:
            self.frame_view.apply_frame_batch(frames)
        return snap

    def reset_to_defaults(self) -> StudioFormStateResult:
        snap = self._client.reset_fields()
        self._apply_snapshot_to_local_state(snap)
        return snap

    def apply_source_text(self, source_code: str) -> StudioFormStateResult:
        snap = self._client.apply_source(source_code)
        self._apply_snapshot_to_local_state(snap)
        return snap

    def _on_apply_source_clicked(self) -> None:
        self.apply_source_text(self.source_editor.toPlainText())

    def start_remote_run(self) -> StudioRunStatusResult:
        status = self._client.start_run(run_label=f"qt-{int(time.time())}")
        self.status_label.setText(
            f"{status.phase}: {status.status_line or status.run_id}"
        )
        frames = self._client.get_frames()
        if frames.channels:
            self.frame_view.apply_frame_batch(frames)
        return status

    def cancel_remote_run(self) -> StudioRunStatusResult:
        status = self._client.cancel_run()
        self.status_label.setText(
            f"{status.phase}: {status.status_line or 'cancelled'}"
        )
        return status

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._subscription.close()
        self._object_state.off_state_changed(self._on_local_state_changed)
        self.declared_form.leave_state()
        self.deregister_host_switcher(self.host_switcher)
        close_service_access(self._client.access)
        super().closeEvent(event)


def run_remote_formgen_apk(
    config_type: type[_ConfigT] | None,
    default_config_factory: Callable[[], DeclaredRecord],
    *,
    app_title: str,
    service_namespace: str,
    peer_discoveries: tuple[PeerServiceDiscovery, ...] = (),
    local_service: LocalStudioServiceFactory[_ConfigT] = UnavailableLocalStudioService(),
) -> None:
    """Single-declaration Android & thin-client Qt6 lifecycle shared across all FormGen apps."""
    layout = ApkStorageLayout.current()
    prepare_android_qt_pre_app()
    app = QApplication(sys.argv[:1])
    prepare_android_qt_post_app()
    install_glyph_fonts(app)
    FingerScrolling.install(app, FingerScrollGesture.of_platform())

    session = layout.open_session_record()
    memory = SuspendedMemory()

    def on_app_state_changed(announced: Qt.ApplicationState) -> None:
        session.changed(announced)
        for settled in settled_states(announced):
            memory.changed(settled)

    app.applicationStateChanged.connect(on_app_state_changed)
    store = HeldUiProfiles(service_namespace=service_namespace)
    try:
        window = QtRemoteFormGenWindow.from_apk_bootstrap(
            config_type,
            default_config_factory,
            app_title=app_title,
            service_namespace=service_namespace,
            layout=layout,
            profile_store=store,
            peer_discoveries=peer_discoveries,
            local_service=local_service,
        )
        window.showMaximized()
        window.safe_area_watcher.bind_window_handle()
        app.exec()
    except BaseException as exc:
        session.ended(f"failed {type(exc).__name__}")
        raise
    else:
        session.ended("closed")


def run_remote_studio_apk(
    *,
    app_title: str,
    service_namespace: str,
    peer_discoveries: tuple[PeerServiceDiscovery, ...] = (),
) -> None:
    """Zero-domain-import Android Qt6 thin-client Studio delegating to ``run_remote_formgen_apk`` at ``b = 1``."""
    run_remote_formgen_apk(
        None,
        UnpairedStudioPlaceholder,
        app_title=app_title,
        service_namespace=service_namespace,
        peer_discoveries=peer_discoveries,
    )


__all__ = [
    "run_remote_studio_apk",
    "FRAMES_VIEW_KEY",
    "FORM_VIEW_KEY",
    "RUN_VIEW_KEY",
    "STUDIO_OBSERVATION_VIEWS",
    "BoundLocalStudioService",
    "LocalFormGenServiceAccess",
    "LocalStudioServiceFactory",
    "QtArrayFrameView",
    "QtRemoteFormGenWindow",
    "UnavailableLocalStudioService",
    "close_service_access",
    "decode_transfer_payload_qimage",
    "run_remote_formgen_apk",
]
