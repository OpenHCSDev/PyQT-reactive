from functools import partial
"""Global window registry for scoped singleton windows with navigation support.

Ensures only one window per scope_id exists at a time and provides navigation
API for inheritance tracking (click field → open window + scroll to source).

Architecture:
- Centralized registry (like ObjectStateRegistry pattern)
- Singleton windows per scope_id
- Extensible navigation protocol
- Auto-cleanup on window close
- Fail-loud if window deleted but still in registry

Example Usage:

    # Basic: Show or focus existing window
    WindowManager.show_or_focus(
        scope_id="plate1",
        window_factory=lambda: ConfigWindow(...)
    )

    # Future: Navigate to specific field for inheritance tracking
    WindowManager.focus_and_navigate(
        scope_id="plate1",
        field_path="well_filter_config.well_filter"  # Scroll to this field
    )
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, TypeVar

import shiboken6
from PySide6.QtCore import QMetaObject, QObject, QRect, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from pyqt_reactive.core.deferred_callback import DeferredCallback
from pyqt_reactive.services.window_navigation import (
    NullWindowNavigationDriver,
    RegisteredWindowNavigationRequest,
    RegisteredWindowNavigationCompletion,
    WindowNavigationDispatch,
    WindowNavigationDriver,
)

if TYPE_CHECKING:
    from formbridge.services.window_code_document import WindowCodeDocumentDriver

logger = logging.getLogger(__name__)
WindowProjectionT = TypeVar("WindowProjectionT")


class WindowLookupStatus(Enum):
    PRESENT = "present"
    MISSING = "missing"
    HIDDEN = "hidden"
    STALE = "stale"


@dataclass(frozen=True)
class WindowLookupResult:
    scope_id: str
    status: WindowLookupStatus
    window: QWidget | None = None

    @property
    def is_present(self) -> bool:
        return self.status is WindowLookupStatus.PRESENT and self.window is not None


def _defer_if_window_valid(window: QWidget, delay_ms: int, callback: Callable[[], None]) -> None:
    if shiboken6.isValid(window):
        DeferredCallback(window, delay_ms, callback)


def _clear_tracked_navigation_retry(
    counts: dict[RegisteredWindowNavigationRequest, int],
    watchers: dict[RegisteredWindowNavigationRequest, QMetaObject.Connection],
    request: RegisteredWindowNavigationRequest,
) -> None:
    counts.pop(request, None)
    if request in watchers:
        connection = watchers.pop(request)
        if shiboken6.isValid(request.window):
            QObject.disconnect(connection)


def _record_tracked_navigation_retry(
    counts: dict[RegisteredWindowNavigationRequest, int],
    watchers: dict[RegisteredWindowNavigationRequest, QMetaObject.Connection],
    request: RegisteredWindowNavigationRequest,
    max_retries: int,
) -> int | None:
    current = counts[request] if request in counts else 0
    if current >= max_retries:
        return None
    if request not in watchers:
        watchers[request] = request.window.destroyed.connect(
            lambda _obj=None, req=request: (counts.pop(req, None), watchers.pop(req, None))
        )
    counts[request] = current + 1
    return current + 1


def _run_deferred_window_navigation(
    request: RegisteredWindowNavigationRequest,
    navigation_driver: WindowNavigationDriver,
    completed: Callable[[RegisteredWindowNavigationCompletion], None] | None = None,
) -> None:
    """Deferred navigation bound to the target window lifetime."""
    driver = navigation_driver
    finished = False
    destroyed_connection: QMetaObject.Connection | None = None

    def finish(result: RegisteredWindowNavigationCompletion):
        nonlocal finished, destroyed_connection
        if finished:
            return
        finished = True
        if destroyed_connection is not None:
            conn = destroyed_connection
            destroyed_connection = None
            if shiboken6.isValid(request.window):
                QObject.disconnect(conn)
        _clear_tracked_navigation_retry(WindowManager._navigation_retry_counts, WindowManager._navigation_retry_watchers, request)
        if completed is not None:
            completed(result)

    def _check_and_navigate():
        """Check if widgets are ready, navigate or schedule retry."""
        if finished:
            return
        try:
            request.window.windowTitle()
        except RuntimeError:
            logger.debug("[WINDOW_MGR] Window deleted during deferred navigation")
            finish(RegisteredWindowNavigationCompletion(False, window_alive=False))
            return

        try:
            readiness = driver.readiness(request)
        except Exception as exc:
            logger.debug("[WINDOW_MGR] Navigation failed", exc_info=True)
            finish(RegisteredWindowNavigationCompletion(False, error=exc))
            return
        if not readiness.window_alive:
            finish(RegisteredWindowNavigationCompletion(False, window_alive=False))
            return
        if readiness.needs_wait:
            scheduled = WindowManager._schedule_navigation_retry(
                request,
                driver,
                _check_and_navigate,
            )
            if scheduled:
                logger.debug(
                    "[WINDOW_MGR] Registered navigation retry (wait_reason=%s)",
                    readiness.wait_reason,
                )
            else:
                finish(RegisteredWindowNavigationCompletion(
                    False, wait_reason=readiness.wait_reason,
                ))
            return

        try:
            if not driver.accepts(request):
                finish(RegisteredWindowNavigationCompletion(
                    False, error=ValueError("Navigation target is no longer accepted."),
                ))
                return
            driver.execute(request)
            exposure = driver.target_exposed(request)
        except Exception as exc:
            logger.debug("[WINDOW_MGR] Navigation failed", exc_info=True)
            finish(RegisteredWindowNavigationCompletion(False, error=exc))
        else:
            finish(RegisteredWindowNavigationCompletion(True, exposure))

    # Step 1: Defer to after current event loop while bound to the window's native lifetime
    if not shiboken6.isValid(request.window):
        finish(RegisteredWindowNavigationCompletion(False, window_alive=False))
        return
    destroyed_connection = request.window.destroyed.connect(
        lambda _obj=None: finish(
            RegisteredWindowNavigationCompletion(False, window_alive=False)
        )
    )
    DeferredCallback(request.window, 0, _check_and_navigate)


class WindowManager:
    """Global registry for scoped windows with navigation support.

    Ensures only one window per scope_id exists at a time.
    Provides navigation API for focusing windows and scrolling to items/fields.

    Patterns:
    - Singleton windows per scope (like ObjectStateRegistry for states)
    - Navigation protocol (optional methods, duck typing)
    - Auto-cleanup on close (no manual unregistration needed)
    - Fail-loud on stale references
    """

    # Global registry of open windows by scope_id
    _scoped_windows: dict[str, QWidget] = {}
    _navigation_drivers: dict[str, WindowNavigationDriver] = {}
    _code_document_drivers: dict[str, "WindowCodeDocumentDriver"] = {}
    _navigation_retry_counts: dict[RegisteredWindowNavigationRequest, int] = {}
    _navigation_retry_watchers: dict[RegisteredWindowNavigationRequest, QMetaObject.Connection] = {}

    @staticmethod
    def visible_top_level_windows() -> tuple[QWidget, ...]:
        """Return live, visible Qt top-level windows.

        Qt may briefly retain Python wrappers whose underlying C++ objects have
        already been destroyed.  Consumers must reject those wrappers before
        invoking any QWidget API.
        """

        if QApplication.instance() is None:
            return ()
        return tuple(
            widget
            for widget in QApplication.topLevelWidgets()
            if shiboken6.isValid(widget) and widget.isWindow() and widget.isVisible()
        )

    @staticmethod
    def project_live_window(
        window: QWidget,
        projection: Callable[[QWidget], WindowProjectionT],
    ) -> WindowProjectionT | None:
        """Project one window while containing Qt object deletion at this boundary.

        A Python wrapper can pass a liveness check and then lose its owned C++
        object before the projection reads it.  Only deletion invalidation is
        suppressed; an unrelated ``RuntimeError`` from the projection remains
        visible to the caller.
        """

        if not shiboken6.isValid(window):
            return None
        try:
            return projection(window)
        except RuntimeError:
            if not shiboken6.isValid(window):
                return None
            raise

    @classmethod
    def _resolve_registered_window(
        cls,
        scope_id: str,
        *,
        require_visible: bool = False,
    ) -> WindowLookupResult:
        if scope_id not in cls._scoped_windows:
            return WindowLookupResult(scope_id, WindowLookupStatus.MISSING)
        window = cls._scoped_windows[scope_id]

        if not shiboken6.isValid(window):
            result = WindowLookupResult(
                scope_id,
                WindowLookupStatus.STALE,
                window,
            )
            cls._drop_resolved_window(result)
            return result

        visible = window.isVisible()
        if require_visible and not visible:
            cls.unregister(scope_id, window)
            return WindowLookupResult(scope_id, WindowLookupStatus.HIDDEN)

        return WindowLookupResult(scope_id, WindowLookupStatus.PRESENT, window)

    @classmethod
    def _drop_resolved_window(cls, result: WindowLookupResult) -> None:
        if result.status is WindowLookupStatus.STALE and result.window is not None:
            cls.unregister(result.scope_id, result.window)

    @classmethod
    def _navigation_driver(cls, scope_id: str) -> WindowNavigationDriver:
        if scope_id in cls._navigation_drivers:
            return cls._navigation_drivers[scope_id]
        return NullWindowNavigationDriver()

    @classmethod
    def position_window_near_cursor(
        cls,
        window: QWidget,
        offset: int = 0,
        avoid_widgets: Sequence[QWidget] = (),
    ) -> None:
        """Place window centered on mouse cursor without overlapping floating windows."""
        resolved_avoid_widgets = tuple(avoid_widgets)
        cursor_pos = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor_pos)
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return

        available = screen.availableGeometry()
        size = window.size()
        if size.isEmpty():
            size = window.sizeHint()
        width = size.width()
        height = size.height()

        bounds_left = available.left()
        bounds_top = available.top()
        bounds_right = bounds_left + available.width()
        bounds_bottom = bounds_top + available.height()

        base_x = cursor_pos.x() - (width // 2) + offset
        base_y = cursor_pos.y() - (height // 2) + offset

        def clamp(x: int, y: int) -> tuple[int, int]:
            return (
                min(max(x, bounds_left), bounds_right - width),
                min(max(y, bounds_top), bounds_bottom - height),
            )

        avoid_rects = []
        for widget in resolved_avoid_widgets:
            try:
                avoid_rects.append(widget.frameGeometry())
            except RuntimeError:
                continue

        def intersects_any(rect: QRect) -> bool:
            for widget in WindowManager.visible_top_level_windows():
                if widget is window:
                    continue
                if isinstance(widget, QMainWindow):
                    continue
                try:
                    other = widget.frameGeometry()
                except RuntimeError:
                    continue
                if rect.intersects(other):
                    return True
            for other in avoid_rects:
                if rect.intersects(other):
                    return True
            return False

        candidates: list[tuple[int, int]] = []
        gap = 12
        for avoid in avoid_rects:
            if avoid.contains(cursor_pos):
                candidates.extend(
                    [
                        (avoid.right() + gap, cursor_pos.y() - (height // 2)),
                        (avoid.left() - width - gap, cursor_pos.y() - (height // 2)),
                        (cursor_pos.x() - (width // 2), avoid.bottom() + gap),
                        (cursor_pos.x() - (width // 2), avoid.top() - height - gap),
                    ]
                )
                break

        if len(candidates) == 0:
            candidates.append((base_x, base_y))

        step = 32
        rings = 12
        for r in range(1, rings + 1):
            delta = r * step
            candidates.extend(
                [
                    (base_x + delta, base_y),
                    (base_x - delta, base_y),
                    (base_x, base_y + delta),
                    (base_x, base_y - delta),
                    (base_x + delta, base_y + delta),
                    (base_x + delta, base_y - delta),
                    (base_x - delta, base_y + delta),
                    (base_x - delta, base_y - delta),
                ]
            )

        for candidate_x, candidate_y in candidates:
            x, y = clamp(candidate_x, candidate_y)
            rect = QRect(x, y, width, height)
            if not intersects_any(rect):
                window.move(x, y)
                return

        x, y = clamp(base_x, base_y)
        window.move(x, y)

    @classmethod
    def _focus_window(cls, window: QWidget, scope_id: str) -> None:
        """Show, raise, activate, and restore a registered window."""
        if not window.isVisible():
            window.show()

        app = QApplication.instance()
        is_already_active = app is not None and app.activeWindow() == window
        if is_already_active:
            logger.debug(
                "[WINDOW_MGR] Window already active, skipping raise/activate: %s",
                scope_id,
            )
        else:
            window.raise_()
            window.activateWindow()

        if window.isMinimized():
            window.showNormal()

    @classmethod
    def show_or_focus(
        cls,
        scope_id: str,
        window_factory: Callable[[], QWidget],
        item_id: str | None = None,
        field_path: str | None = None,
        navigation_driver: WindowNavigationDriver | None = None,
        code_document_driver: "WindowCodeDocumentDriver | None" = None,
    ) -> QWidget:
        """Show window for scope_id. Reuse existing or create new.

        If window already exists for this scope_id, brings it to front.
        Otherwise, creates new window using factory and registers it.

        Auto-cleanup: Window is automatically unregistered when closed.

        IMPORTANT: Navigation is deferred to handle async widget creation.
        The scroll/flash only triggers after:
        1. Window is shown and painted
        2. The owning form reports build completion

        Args:
            scope_id: Unique identifier for the window (e.g., plate path, step scope)
            window_factory: Callable that creates the window if needed
            item_id: Optional item to select after showing (e.g., list index)
            field_path: Optional field to highlight after showing
                (e.g., "well_filter_config.well_filter")

        Returns:
            The window (existing or newly created)

        Example:
            def create_config_window():
                return ConfigWindow(
                    config_class=PipelineConfig,
                    initial_config=current_config,
                    scope_id="plate1"
                )

            window = WindowManager.show_or_focus("plate1", create_config_window)

            # Show and navigate to field
            WindowManager.show_or_focus(
                "plate1",
                create_config_window,
                field_path="well_filter_config.well_filter"
            )
        """
        # Check if window exists and is still valid
        lookup = cls._resolve_registered_window(scope_id)
        if lookup.is_present:
            window = lookup.window
            cls._focus_window(window, scope_id)
            logger.debug(
                "[WINDOW_MGR] Focused existing window for scope: %s",
                scope_id,
            )

            if item_id is not None or field_path is not None:
                cls._dispatch_navigation(
                    scope_id,
                    window,
                    item_id=item_id,
                    field_path=field_path,
                )

            return window

        # Create new window
        logger.debug(f"[WINDOW_MGR] Creating new window for scope: {scope_id}")
        window = window_factory()
        cls.register(
            scope_id,
            window,
            navigation_driver=navigation_driver,
            code_document_driver=code_document_driver,
        )

        # Auto-cleanup on close (hook into closeEvent)
        original_close = window.closeEvent

        def close_wrapper(event):
            cls.unregister(scope_id, window)
            original_close(event)

        window.closeEvent = close_wrapper

        # Show window
        window.show()
        QTimer.singleShot(0, lambda: cls.position_window_near_cursor(window))

        # Defer navigation if requested (waits for async widget creation)
        if item_id is not None or field_path is not None:
            cls._dispatch_navigation(
                scope_id,
                window,
                item_id=item_id,
                field_path=field_path,
            )

        logger.debug(
            f"[WINDOW_MGR] Registered and showed new window for scope: {scope_id}"
        )
        return window

    @classmethod
    def focus_and_navigate(
        cls, scope_id: str, item_id: str | None = None, field_path: str | None = None
    ) -> bool:
        """Focus window and navigate to specific item/field.

        Brings window to front and optionally navigates to item/field.
        Navigation only works when the registered navigation driver accepts the target.

        IMPORTANT: Uses deferred navigation to handle async widget creation.
        The scroll/flash only triggers after:
        1. Window is shown and painted
        2. The owning form reports build completion

        Args:
            scope_id: Window to focus
            item_id: Optional item to select (e.g., list index, tab name)
            field_path: Optional field to highlight (e.g., "well_filter_config.well_filter")

        Returns:
            True if window was found and focused, False otherwise

        Example:
            # Focus window and scroll to field (for inheritance tracking)
            WindowManager.focus_and_navigate(
                scope_id="plate1",
                field_path="well_filter_config.well_filter"
            )

            # Focus window and select item
            WindowManager.focus_and_navigate(
                scope_id="plate1::step_3",
                item_id="3"  # Select step 3 in list
            )
        """
        return cls.focus_and_navigate_result(
            scope_id,
            item_id=item_id,
            field_path=field_path,
        ).focused

    @classmethod
    def focus_and_navigate_result(
        cls,
        scope_id: str,
        item_id: str | None = None,
        field_path: str | None = None,
        *,
        requested_scope_id: str | None = None,
        completed: Callable[[RegisteredWindowNavigationCompletion], None] | None = None,
    ) -> WindowNavigationDispatch:
        """Focus a scope window and report whether its driver accepted the target."""

        lookup = cls._resolve_registered_window(scope_id)
        if not lookup.is_present:
            logger.debug(
                f"[WINDOW_MGR] Cannot navigate - window not open for scope: {scope_id}"
            )
            return WindowNavigationDispatch(
                focused=False,
                target_requested=item_id is not None or field_path is not None,
                target_accepted=False,
            )
        window = lookup.window

        cls._focus_window(window, scope_id)

        logger.debug(f"[WINDOW_MGR] Focused window for scope: {scope_id}")

        # Defer navigation to handle async widget creation
        # This ensures scroll/flash only happens after:
        # 1. Window is painted (QTimer.singleShot(0, ...))
        # 2. Target widgets exist (_on_build_complete_callbacks)
        return cls._dispatch_navigation(
            scope_id,
            window,
            item_id=item_id,
            field_path=field_path,
            requested_scope_id=requested_scope_id,
            completed=completed,
        )

    @classmethod
    def _dispatch_navigation(
        cls,
        scope_id: str,
        window: QWidget,
        *,
        item_id: str | None = None,
        field_path: str | None = None,
        requested_scope_id: str | None = None,
        completed: Callable[[RegisteredWindowNavigationCompletion], None] | None = None,
    ) -> WindowNavigationDispatch:
        """Dispatch an accepted target through the driver registered for ``scope_id``."""

        driver = cls._navigation_driver(scope_id)
        return cls.dispatch_widget_navigation(
            window,
            driver,
            requested_scope_id=(
                scope_id if requested_scope_id is None else requested_scope_id
            ),
            item_id=item_id,
            field_path=field_path,
            completed=completed,
        )

    @classmethod
    def dispatch_widget_navigation(
        cls,
        window: QWidget,
        driver: WindowNavigationDriver,
        *,
        requested_scope_id: str,
        item_id: str | None = None,
        field_path: str | None = None,
        completed: Callable[[RegisteredWindowNavigationCompletion], None] | None = None,
    ) -> WindowNavigationDispatch:
        """Navigate an already-focused widget through its declared driver.

        Embedded panes and registered windows share the same admission and
        deferred-readiness lifecycle without a second window registration.
        """
        navigation_request = RegisteredWindowNavigationRequest(
            window=window,
            requested_scope_id=requested_scope_id,
            item_id=item_id,
            field_path=field_path,
        )
        target_accepted = driver.accepts(navigation_request)
        if target_accepted:
            driver.prepare(navigation_request)
            cls._deferred_navigate(navigation_request, driver, completed)

        return WindowNavigationDispatch(
            focused=True,
            target_requested=navigation_request.has_target,
            target_accepted=target_accepted,
        )

    @classmethod
    def focus_widget_and_navigate(
        cls,
        window: QWidget,
        item_id: str | None = None,
        field_path: str | None = None,
    ) -> bool:
        """Focus/navigate the registered scope that owns a concrete Qt window."""
        target_window = window.window()
        for scope_id, registered_window in cls._scoped_windows.items():
            if (
                registered_window is window
                or registered_window.window() is target_window
            ):
                return cls.focus_and_navigate(
                    scope_id,
                    item_id=item_id,
                    field_path=field_path,
                )
        return False

    _MAX_NAVIGATION_RETRIES = 10
    _NAVIGATION_RETRY_DELAY_MS = 50


    @classmethod
    def _schedule_navigation_retry(
        cls,
        request: RegisteredWindowNavigationRequest,
        driver: WindowNavigationDriver,
        check_and_navigate: Callable[[], None],
    ) -> bool:
        if not shiboken6.isValid(request.window):
            _clear_tracked_navigation_retry(cls._navigation_retry_counts, cls._navigation_retry_watchers, request)
            return False
        if driver.register_readiness_callback(
            request,
            partial(_defer_if_window_valid, request.window, cls._NAVIGATION_RETRY_DELAY_MS, check_and_navigate),
        ):
            _clear_tracked_navigation_retry(cls._navigation_retry_counts, cls._navigation_retry_watchers, request)
            return True
        next_retry = _record_tracked_navigation_retry(
            cls._navigation_retry_counts, cls._navigation_retry_watchers, request, cls._MAX_NAVIGATION_RETRIES,
        )
        if next_retry is None:
            logger.warning("[WINDOW_MGR] Max retries reached for navigation")
            return False
        DeferredCallback(request.window, cls._NAVIGATION_RETRY_DELAY_MS, check_and_navigate)
        return True

    @classmethod
    def _deferred_navigate(
        cls,
        request: RegisteredWindowNavigationRequest,
        navigation_driver: WindowNavigationDriver,
        completed: Callable[[RegisteredWindowNavigationCompletion], None] | None = None,
    ) -> None:
        _run_deferred_window_navigation(request, navigation_driver, completed)

    @classmethod
    def register(
        cls,
        scope_id: str,
        window: QWidget,
        navigation_driver: WindowNavigationDriver | None = None,
        code_document_driver: "WindowCodeDocumentDriver | None" = None,
    ) -> None:
        """Register a window for singleton tracking.

        Used by windows that manage their own show() behavior (e.g., BaseFormDialog).
        The window is responsible for calling this from its show() method.

        IMPORTANT: The window must call unregister() in its closeEvent to allow reopening.
        BaseFormDialog does this automatically.

        Args:
            scope_id: Unique identifier for the window
            window: The window to register

        Example:
            class MyWindow(QDialog):
                def show(self):
                    scope_key = ScopeKey(self.scope_id).child(type(self).__name__)
                    if WindowManager.is_open(scope_key):
                        WindowManager.focus_and_navigate(scope_key)
                        return  # Don't show duplicate
                    WindowManager.register(scope_key, self)
                    super().show()

                def closeEvent(self, event):
                    WindowManager.unregister(scope_key, self)
                    super().closeEvent(event)
        """
        existing = cls._resolve_registered_window(scope_id)
        if existing.is_present and existing.window is not window:
            raise RuntimeError(
                f"Window scope {scope_id!r} is already owned by a live window."
            )

        cls._scoped_windows[scope_id] = window
        if navigation_driver is None:
            cls._navigation_drivers[scope_id] = NullWindowNavigationDriver()
        else:
            cls._navigation_drivers[scope_id] = navigation_driver
        if code_document_driver is not None:
            cls._code_document_drivers[scope_id] = code_document_driver

        # Eagerly create flash overlay so OpenGL context is ready before any flashes
        # This prevents first-paint glitches when GL initializes mid-render
        from pyqt_reactive.animation import WindowFlashOverlay

        WindowFlashOverlay.get_for_window(window)

        logger.debug(f"[WINDOW_MGR] Registered window for scope: {scope_id}")

    @classmethod
    def unregister(cls, scope_id: str, window: QWidget) -> bool:
        """Unregister the exact window that owns a singleton scope.

        A delayed close from an older window cannot evict a newer registration
        that happens to reuse the same scope.

        Args:
            scope_id: Scope to unregister.
            window: Exact registered owner requesting removal.
        """
        registered = cls._scoped_windows.get(scope_id)
        if registered is not window:
            return False

        from pyqt_reactive.animation import WindowFlashOverlay

        WindowFlashOverlay.cleanup_window(registered)
        del cls._scoped_windows[scope_id]
        cls._navigation_drivers.pop(scope_id, None)
        cls._code_document_drivers.pop(scope_id, None)
        logger.debug(f"[WINDOW_MGR] Unregistered window: {scope_id}")
        return True

    @classmethod
    def get_code_document_scopes(cls) -> list[str]:
        """Return open window scopes with registered code-document drivers."""
        open_scopes = set(cls.get_open_scopes())
        return [
            scope_id
            for scope_id in cls._code_document_drivers
            if scope_id in open_scopes
        ]

    @classmethod
    def is_open(cls, scope_id: str) -> bool:
        """Check if window is currently open and visible for scope_id.

        Args:
            scope_id: Scope to check

        Returns:
            True if window exists, is valid, AND is visible, False otherwise
        """
        lookup = cls._resolve_registered_window(scope_id, require_visible=True)
        return lookup.is_present

    @classmethod
    def get_window(cls, scope_id: str) -> QWidget | None:
        """Return the window instance for a scope_id if present.

        Args:
            scope_id: Scope to lookup

        Returns:
            Window instance or None if not registered
        """
        lookup = cls._resolve_registered_window(scope_id)
        if lookup.is_present:
            return lookup.window
        return None

    @classmethod
    def close_window(cls, scope_id: str) -> bool:
        """Programmatically close window for scope_id.

        Args:
            scope_id: Scope to close

        Returns:
            True if window was found and closed, False otherwise
        """
        lookup = cls._resolve_registered_window(scope_id)
        if not lookup.is_present:
            return False

        lookup.window.close()  # Triggers closeEvent -> auto-cleanup
        return True

    @classmethod
    def get_open_scopes(cls) -> list[str]:
        """Get list of all currently open window scopes.

        Cleans up stale references as side effect.

        Returns:
            List of scope_ids for open windows
        """
        valid_scopes = []
        stale_scopes = []

        for scope_id, window in cls._scoped_windows.items():
            try:
                window.isVisible()
                valid_scopes.append(scope_id)
            except RuntimeError:
                stale_scopes.append(scope_id)

        # Cleanup stale references
        for scope_id in stale_scopes:
            del cls._scoped_windows[scope_id]
            if scope_id in cls._navigation_drivers:
                del cls._navigation_drivers[scope_id]
            if scope_id in cls._code_document_drivers:
                del cls._code_document_drivers[scope_id]
            logger.debug(f"[WINDOW_MGR] Cleaned up stale reference: {scope_id}")

        return valid_scopes
