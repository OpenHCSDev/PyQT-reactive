"""
Base Form Dialog for PySide6.

Generic base class for managed ObjectState-backed dialogs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton

from pyqt_reactive.services.window_manager import WindowManager
from pyqt_reactive.services.window_navigation import (
    NullWindowNavigationDriver,
    WindowNavigationDriver,
)
from formbridge.services.window_code_document import WindowCodeDocumentDriver
@dataclass(frozen=True, slots=True)
class DirtyWindowPresentation:
    """Presentation state for a form window's dirty/signature-diff markers."""

    window_title: str
    header_text: str
    save_label: str
    is_dirty: bool
    has_signature_diff: bool
    mark_save_label_dirty: bool = True


@dataclass(slots=True)
class DirtyWindowStateTracker:
    """Track ObjectState dirty status for managed form windows."""

    state_provider: Callable[[], "ObjectState | None"]
    change_emitter: Callable[[bool], None]
    has_changes: bool = False

    @property
    def is_dirty(self) -> bool:
        state = self.state_provider()
        if state is None:
            return False
        return bool(state.is_raw_dirty)

    @property
    def has_signature_diff(self) -> bool:
        state = self.state_provider()
        if state is None:
            return False
        return bool(state.signature_diff_fields)

    def detect_changes(self) -> bool:
        has_changes = self.is_dirty
        if has_changes != self.has_changes:
            self.has_changes = has_changes
            self.change_emitter(has_changes)
        return has_changes
from pyqt_reactive.theming import AccentChromeColors
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from pyqt_reactive.widgets.shared.config_tree_contracts import ScopeColorSchemeHost
from pyqt_reactive.services.scope_color_service import ScopeColorService
from objectstate import ScopeKey
from pyqt_reactive.widgets.shared.scope_color_utils import get_scope_color_scheme

if TYPE_CHECKING:
    from objectstate import ObjectState

    from pyqt_reactive.forms.parameter_form_manager import ParameterFormManager


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ManagedStateRestorePolicy:
    """ObjectState restore behavior for managed window close/cancel."""

    propagate_descendants: bool = True

    def restore(self, state: "ObjectState") -> None:
        """Restore ObjectState according to this policy."""
        state.restore_saved(propagate_descendants=self.propagate_descendants)


@dataclass(frozen=True, slots=True)
class ManagedWindowActionCapabilities:
    """Agent-visible actions supported by a managed form window."""

    save_and_close: bool = False
    save_without_close: bool = False
    discard_and_close: bool = True


class BaseManagedWindow(QDialog, ScopeColorSchemeHost):
    """Base class for managed windows with WindowManager integration.

    Subclasses declare their ObjectState/form lifecycle through hooks instead
    of relying on structural attribute discovery.
    """

    _scope_color_scheme = None
    _step_index: int | None = None  # For border pattern based on actual position
    changes_detected = Signal(bool)

    scope_id: str | None = None
    state: "ObjectState | None" = None
    state_restore_policy = ManagedStateRestorePolicy()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._flash_overlay_cleaned = False
        self._change_detection_connected = False
        self._managed_resource_cleanup_done = False
        self._dirty_window_state = DirtyWindowStateTracker(
            state_provider=lambda: self.state,
            change_emitter=self.changes_detected.emit,
        )
        self.changes_detected.connect(self.on_changes_detected)

    def setup_save_button(self, button: QPushButton, save_callback: Callable) -> None:
        """Connect a save button with Shift+Click save-without-close behavior."""

        def on_save_clicked() -> None:
            from PySide6.QtWidgets import QApplication

            modifiers = QApplication.keyboardModifiers()
            is_shift = modifiers & Qt.KeyboardModifier.ShiftModifier
            save_callback(close_window=not is_shift)

        button.clicked.connect(on_save_clicked)

    def form_managers(self) -> tuple["ParameterFormManager", ...]:
        """Return root form managers participating in change detection."""
        return ()

    def window_navigation_driver(self) -> WindowNavigationDriver:
        """Return the WindowManager navigation driver for this window."""
        return NullWindowNavigationDriver()

    def window_code_document_driver(self) -> WindowCodeDocumentDriver | None:
        """Return the optional code-document driver for this window."""
        return None

    def window_manager_scope_id(self) -> str | None:
        """Return the scope key used for WindowManager registration.

        The ObjectState scope is usually the same value, but some applications
        expose a stable UI/window id for a scope whose ObjectState id is not
        user-facing.
        """
        return self.scope_id

    @property
    def dirty_state(self) -> DirtyWindowStateTracker:
        """Return shared dirty/signature tracking for this window."""
        return self._dirty_window_state

    def dirty_window_widgets(self) -> tuple[QLabel, QPushButton] | None:
        """Return widgets updated by dirty presentation, if this window has them."""
        return None

    def dirty_window_presentation(self) -> DirtyWindowPresentation | None:
        """Return current dirty-state presentation, if this window has one."""
        return None

    def managed_window_action_capabilities(
        self,
    ) -> ManagedWindowActionCapabilities:
        """Return agent-visible managed-window actions for this window."""
        return ManagedWindowActionCapabilities()

    def agent_save_managed_window(self, *, close_window: bool) -> None:
        """Save this managed window through its domain save workflow."""
        raise NotImplementedError(f"{type(self).__name__} does not expose managed-window save.")

    def agent_discard_and_close_managed_window(self) -> None:
        """Discard unsaved edits and close through the normal cancel path."""
        self.reject()

    def require_managed_state_mutation_allowed(self) -> None:
        """Application hook authorizing save/discard state mutations."""

    def managed_state_mutation_allowed(self, action: str) -> bool:
        """Project failed mutation authorization through one window boundary."""

        try:
            self.require_managed_state_mutation_allowed()
        except Exception as error:
            QMessageBox.warning(self, f"{action} Rejected", str(error))
            return False
        return True

    def restore_managed_state(self) -> None:
        """Restore state owned by this managed window."""

        state = self.state
        if state:
            self.state_restore_policy.restore(state)

    def before_managed_reject(self) -> None:
        """Subclass hook before an authorized reject."""

    def after_managed_reject(self) -> None:
        """Subclass hook after an authorized reject."""

    def before_managed_close(self) -> None:
        """Subclass hook before an authorized close event."""

    def apply_dirty_window_presentation(self) -> None:
        """Apply this window's current dirty presentation to its widgets."""
        widgets = self.dirty_window_widgets()
        presentation = self.dirty_window_presentation()
        if widgets is None or presentation is None:
            return
        header_label, save_button = widgets
        self.apply(
            window=self,
            header_label=header_label,
            save_button=save_button,
            presentation=presentation,
        )

    def detect_changes(self) -> None:
        """Detect edits through the shared ObjectState dirty tracker."""
        self._dirty_window_state.detect_changes()

    def on_changes_detected(self, has_changes: bool) -> None:
        """React to managed dirty-state changes."""
        del has_changes
        self.apply_dirty_window_presentation()

    def show(self) -> None:
        """Override show to enforce singleton-per-scope behavior."""
        scope_key = self.window_manager_scope_id()
        if scope_key is None:
            super().show()
            self._schedule_managed_window_visual_refresh()
            return

        if WindowManager.is_open(scope_key):
            WindowManager.focus_and_navigate(scope_key)
            logger.debug("[SINGLETON] Focused existing window for %s", scope_key)
            return

        WindowManager.register(
            scope_key,
            self,
            navigation_driver=self.window_navigation_driver(),
            code_document_driver=self.window_code_document_driver(),
        )
        super().show()
        self._schedule_managed_window_visual_refresh()
        QTimer.singleShot(0, self.position_on_show)
        logger.debug("[SINGLETON] Registered and showed new window for %s", scope_key)

    def position_on_show(self) -> None:
        """Where a newly shown window goes, once Qt has shown it: near the cursor, clear of
        the other floating windows. A host that places its windows itself (a phone app
        filling its window, a dialog centred over its app) answers this instead."""
        WindowManager.position_window_near_cursor(self)

    def _schedule_managed_window_visual_refresh(self) -> None:
        """Refresh window-level visual infrastructure once Qt has shown the window."""
        QTimer.singleShot(0, self._refresh_managed_window_visuals)

    def _refresh_managed_window_visuals(self) -> None:
        """Ensure this visible window owns current flash overlay registrations."""
        from pyqt_reactive.animation import WindowFlashOverlay

        WindowFlashOverlay.get_for_window(self)
        self._flash_overlay_cleaned = False
        for form_manager in self.form_managers():
            form_manager.form_tree.root().reregister_flash_elements()

    def accept(self):
        """Mark the managed ObjectState saved before accepting the dialog."""
        state = self.state
        if state:
            logger.debug("[BASE_FORM_DIALOG] Marking ObjectState as saved on accept")
            state.mark_saved()

        self.accept_committed_state()

    def accept_committed_state(self) -> None:
        """Accept after a specialized window has committed all owned states."""
        super().accept()
        self._unregister_managed_window()
        self._cleanup_window_flash_overlay()
        self._cleanup_managed_resources()

    def mark_saved_and_refresh_all(self) -> None:
        """Mark the managed state saved and notify other windows."""
        state = self.state
        if state:
            logger.debug("[BASE_FORM_DIALOG] Marking ObjectState as saved")
            state.mark_saved()

        from objectstate import ObjectStateRegistry

        ObjectStateRegistry.increment_token(notify=True)
        logger.debug("[BASE_FORM_DIALOG] Triggered global refresh after save")

    def finish_managed_save(self, *, close_window: bool) -> None:
        """Complete a successful managed-window save."""
        if close_window:
            self.accept()
        else:
            self.mark_saved_and_refresh_all()
        self.detect_changes()

    def reject(self):
        """Restore the managed ObjectState before rejecting the dialog."""
        if not self.managed_state_mutation_allowed("Cancel"):
            return
        self.before_managed_reject()
        logger.debug("[BASE_FORM_DIALOG] Restoring ObjectState to saved state")
        self.restore_managed_state()

        super().reject()
        self._unregister_managed_window()
        self._cleanup_window_flash_overlay()
        self._cleanup_managed_resources()
        self.after_managed_reject()

    def closeEvent(self, event):
        """Restore managed state and unregister the window on close."""
        if not self.managed_state_mutation_allowed("Close"):
            event.ignore()
            return
        self.before_managed_close()
        logger.debug("[BASE_FORM_DIALOG] Restoring ObjectState on closeEvent")
        self.restore_managed_state()

        self._unregister_managed_window()
        self._cleanup_window_flash_overlay()
        self._cleanup_managed_resources()
        super().closeEvent(event)

    def _unregister_managed_window(self) -> None:
        """Remove this managed window from WindowManager singleton tracking."""
        scope_key = self.window_manager_scope_id()
        if scope_key:
            WindowManager.unregister(scope_key, self)

    def _cleanup_window_flash_overlay(self) -> None:
        """Release flash overlay resources owned by this top-level window."""
        if self._flash_overlay_cleaned:
            return
        self._flash_overlay_cleaned = True

        from pyqt_reactive.animation import WindowFlashOverlay

        WindowFlashOverlay.cleanup_window(self)

    def _cleanup_managed_resources(self) -> None:
        """Dispose every lifecycle resource owned by this managed window."""
        if self._managed_resource_cleanup_done:
            return
        self._managed_resource_cleanup_done = True

        for form_manager in self.form_managers():
            form_manager.dispose()

    def connect_change_detection(self) -> None:
        """Connect managed form managers to automatic change detection."""
        if self._change_detection_connected:
            return

        form_managers: list[ParameterFormManager] = []
        for form_manager in self.form_managers():
            form_managers.append(form_manager)
            form_managers.extend(self._nested_form_managers(form_manager))

        if not form_managers:
            logger.debug(
                "[CHANGE_DETECTION] No form managers found in %s",
                self.__class__.__name__,
            )
            return

        for form_manager in form_managers:
            form_manager.parameter_changed.connect(self._on_parameter_changed_for_change_detection)
            logger.debug(
                "[CHANGE_DETECTION] Connected to %s parameter_changed",
                form_manager.field_id,
            )

        self._change_detection_connected = True
        logger.debug(
            "[CHANGE_DETECTION] Connected %d form managers in %s",
            len(form_managers),
            self.__class__.__name__,
        )

    def _nested_form_managers(
        self,
        form_manager: "ParameterFormManager",
    ) -> list["ParameterFormManager"]:
        """Return all nested form managers rooted at one explicit form manager."""
        nested: list[ParameterFormManager] = []
        for nested_manager in form_manager.nested_managers.values():
            nested.append(nested_manager)
            nested.extend(self._nested_form_managers(nested_manager))
        return nested

    def _on_parameter_changed_for_change_detection(
        self,
        param_name: str,
        value,
    ) -> None:
        """Handle parameter changes for automatic change detection."""
        del value
        logger.debug(
            "[CHANGE_DETECTION] Calling detect_changes() for %s",
            param_name,
        )
        self.detect_changes()

    def init_scope_border(self) -> None:
        """Initialize scope-based border. Call after scope_id is set.

        If _step_index is set, uses it for border pattern instead of
        extracting from scope_id. This allows windows to match their
        list item's border based on actual position in pipeline.
        """
        scope_id = self.scope_id
        if scope_id is None:
            return

        # Use explicit step_index if set (for windows matching list item position)
        step_index = self._step_index
        self._scope_color_scheme = get_scope_color_scheme(scope_id, step_index=step_index)
        border_style = self._scope_color_scheme.to_stylesheet_step_window_border()
        current_style = self.styleSheet()
        self.setStyleSheet(f"{current_style}\nQDialog {{ {border_style} }}")

        self._subscribe_to_color_changes()

        # Apply accent styling to UI elements (hook for subclasses)
        self.apply_scope_accent_styling()

        self.update()

    def apply_scope_accent_styling(self) -> None:
        """Apply scope accent color to UI elements.

        Override in subclasses to style buttons, tree selection, title, etc.
        Called after _scope_color_scheme is set.
        """
        pass  # Default: no accent styling

    def get_scope_accent_color(self) -> QColor | None:
        """Get the scope accent color (matching border/flash color).

        Returns None if no scope color scheme is set.
        Uses the same tint index as the border layers for consistency.
        """
        if not self._scope_color_scheme:
            return None
        return self._scope_color_scheme.accent_qcolor()

    def get_scope_tree_selection_stylesheet(self) -> str:
        """Generate stylesheet for tree selection matching scope color.

        Returns:
            Stylesheet string or empty string if no scope color
        """
        color = self.get_scope_accent_color()
        if not color:
            return ""

        chrome = AccentChromeColors.resolve(color)

        return f"""
            QTreeWidget::item:selected {{
                background-color: {chrome.background};
                color: {chrome.text};
            }}
            QTreeWidget::item:hover:!selected {{
                background-color: rgba({color.red()}, {color.green()}, {color.blue()}, 76);
            }}
        """

    def _subscribe_to_color_changes(self) -> None:
        service = ScopeColorService.instance()
        scope_id = self.scope_id
        if scope_id is not None:
            service.color_changed.connect(self._on_scope_color_changed)
            service.all_colors_reset.connect(self._on_all_colors_reset)

    def _on_scope_color_changed(self, changed_scope_id: str) -> None:
        scope_id = self.scope_id
        if scope_id is not None and ScopeKey(changed_scope_id).contains(scope_id):
            self._refresh_scope_border()

    def _on_all_colors_reset(self) -> None:
        self._refresh_scope_border()

    def _refresh_scope_border(self) -> None:
        self._scope_color_scheme = None
        self.init_scope_border()

    def paintEvent(self, event) -> None:
        QWidget.paintEvent(self, event)

        if not self._scope_color_scheme:
            return
        layers = self._scope_color_scheme.step_border_layers
        if not layers:
            return
        self._scope_color_scheme.paint_border_layers(
            self,
            self.rect(),
        )

    def apply(
        self,
        *,
        window: QDialog,
        header_label: QLabel,
        save_button: QPushButton,
        presentation: DirtyWindowPresentation,
    ) -> None:
        dirty_prefix = ""
        if presentation.is_dirty:
            dirty_prefix = "* "
        window.setWindowTitle(f"{dirty_prefix}{presentation.window_title}")
        header_label.setText(f"{dirty_prefix}{presentation.header_text}")

        font = header_label.font()
        font.setUnderline(presentation.has_signature_diff)
        header_label.setFont(font)

        save_button.setEnabled(presentation.is_dirty)
        save_prefix = ""
        if presentation.mark_save_label_dirty and presentation.is_dirty:
            save_prefix = dirty_prefix
        save_button.setText(f"{save_prefix}{presentation.save_label}")


class ManagedWindowAction(str, Enum):
    """Closed set of agent-visible managed-window actions."""

    title: str
    side_effects: tuple[str, ...]
    confirmation_required: bool
    is_supported: Callable[[ManagedWindowActionCapabilities], bool]
    dispatch: Callable[[BaseManagedWindow], None]

    def __new__(
        cls,
        value: str,
        title: str,
        side_effects: tuple[str, ...],
        confirmation_required: bool,
        is_supported: Callable[[ManagedWindowActionCapabilities], bool],
        dispatch: Callable[[BaseManagedWindow], None],
    ) -> "ManagedWindowAction":
        member = str.__new__(cls, value)
        member._value_ = value
        member.title = title
        member.side_effects = side_effects
        member.confirmation_required = confirmation_required
        member.is_supported = is_supported
        member.dispatch = dispatch
        return member

    SAVE_AND_CLOSE = (
        "save_and_close",
        "Save and close",
        ("saves_window_state", "closes_window"),
        True,
        lambda capabilities: capabilities.save_and_close,
        lambda window: window.agent_save_managed_window(close_window=True),
    )
    SAVE_WITHOUT_CLOSE = (
        "save_without_close",
        "Save without closing",
        ("saves_window_state",),
        True,
        lambda capabilities: capabilities.save_without_close,
        lambda window: window.agent_save_managed_window(close_window=False),
    )
    DISCARD_AND_CLOSE = (
        "discard_and_close",
        "Discard changes and close",
        ("discards_unsaved_window_state", "closes_window"),
        True,
        lambda capabilities: capabilities.discard_and_close,
        lambda window: window.agent_discard_and_close_managed_window(),
    )
