"""
Abstract Manager Widget - Base class for item list managers.

Consolidates shared UI infrastructure and CRUD patterns from PlateManagerWidget
and PipelineEditorWidget.

Following OpenHCS ABC patterns:
- BaseFormDialog: Lightweight base, subclass controls initialization
- ParameterFormManager: Combined metaclass for PySide6 compatibility
- Template Method Pattern: Base defines flow, subclasses implement hooks
"""

from __future__ import annotations

from abc import ABC, abstractmethod, ABCMeta
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, List, Optional, Tuple, TypeVar
import logging


from formbridge.managers.workflows import (
    ManagerCodeExecutionWorkflow,
    ManagerDeletionWorkflow,
    NullManagerCodeExecutionWorkflow,
    NullManagerDeletionWorkflow,
)


from PySide6.QtWidgets import QWidget, QPushButton, QListWidgetItem
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer, Signal

from pyqt_reactive.core import ReorderableListWidget
from pyqt_reactive.widgets.editors.simple_code_editor import SimpleCodeEditorService
from pyqt_reactive.widgets.shared.list_item_delegate import (
    LAYOUT_ROLE,
    StyledText,
)
from objectstate import DottedFieldPath, ObjectStateRegistry, patch_lazy_constructors
from formbridge.strategies.preview_formatting import (
    FormattingConfig,
    ObjectStatePreviewFormattingService,
)
from pyqt_reactive.animation import FlashMixin
from pyqt_reactive.widgets.shared.manager_ui_scaffold import setup_manager_widget_ui
from formbridge.managers.item_hooks import ManagerItemHooks
from formbridge.managers.preview_formatting import ManagerPreviewFieldFormatter
from formbridge.managers.state_binding import ManagerStateBinding
from pyqt_reactive.widgets.shared.manager_list_updater import (
    ManagerListUpdateOperations,
)
from formbridge.managers.time_travel_binding import ManagerTimeTravelBinding
from formbridge.managers.action_controller import (
    CodeEditorPayload,
    InteractiveCodeEditorSurface,
    ManagerActionController,
    ManagerActionHandler,
    ManagerActionOperations,
    ManagerDynamicActionHandler,
)
from formbridge.managers.selection_controller import (
    ItemIdSelectionPayloadProjection,
    ManagerListSurface,
    ManagerSelectionController,
    ManagerSelectionOperations,
    SelectionPayloadProjection,
)
from pyqt_reactive.widgets.shared.manager_list_visual_state import ManagerListVisualState
FieldFormatter = Callable[[object], str | None]


@dataclass(frozen=True)
class ListItemFormat:
    """Type-safe declarative configuration for list item display format."""

    first_line: tuple[str, ...] = ()
    preview_line: tuple[str, ...] = ()
    detail_line_field: str | None = None
    formatters: dict[str, FieldFormatter] = field(default_factory=dict)
    append_signature_diff_fields: bool = True

    def __post_init__(self) -> None:
        """Reject string-named or otherwise non-callable formatter dispatch."""
        invalid_paths = tuple(
            field_path
            for field_path, formatter in self.formatters.items()
            if not callable(formatter)
        )
        if invalid_paths:
            raise TypeError(
                "List-item formatters must be callables for paths: "
                + ", ".join(invalid_paths)
            )
from formbridge.managers.reorder_controller import (
    ManagerReorderController,
    ManagerReorderOperations,
)
from formbridge.services.service_registry import AutoRegisterServiceMixin
from pyqt_reactive.services.window_navigation import ListItemWindowNavigationDriver
from formbridge.services.window_code_document import WindowCodeDocument, WindowCodeDocumentDriver
from pyqt_reactive.widgets.shared.scope_visual_config import ListItemType
from formbridge.services.host_services import UiHostServices
from formbridge.strategies.status_presentation import (
    DefaultStatusPresentationStrategy,
    StatusPresentationInput,
)
from PySide6.QtWidgets import QLabel
from objectstate.lazy_factory import ALWAYS_VIEWABLE_FIELDS_REGISTRY
from python_introspect import Enableable
from objectstate import ObjectState
from formbridge.strategies.preview_formatting import PreviewSegment
from pyqt_reactive.widgets.shared.list_item_delegate import Segment
from pyqt_reactive.widgets.shared.list_item_delegate import StyledTextLayout
from formbridge.utils.preview_formatters import canonical_declaration_mro
from dataclasses import is_dataclass
from python_introspect import is_enableable

# Backwards compat alias
class QtManagerListSurface(ManagerListSurface):
    """Polymorphic Qt backend for formbridge's ManagerSelectionController."""

    def __init__(self, list_widget: Any, selection_signal: Callable[[], Any]) -> None:
        self._list_widget = list_widget
        self._selection_signal = selection_signal

    def row_count(self) -> int:
        return self._list_widget.count()

    def row_item_at(self, index: int) -> Any:
        return self._list_widget.item(index)

    def row_item_data(self, row_item: Any) -> Any:
        return row_item

    def selected_row_items(self) -> Sequence[Any]:
        return self._list_widget.selectedItems()

    def select_row_item(self, row_item: Any) -> None:
        self._list_widget.setCurrentItem(
            row_item, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )

    def scroll_to_row_item(self, row_item: Any) -> None:
        self._list_widget.scrollToItem(row_item)

    def emit_selection(self, payload: Any) -> None:
        self._selection_signal().emit(payload)


class QtCodeEditorSurface(InteractiveCodeEditorSurface):
    """Opens SimpleCodeEditorService parented to a Qt manager widget."""

    def __init__(self, widget: Any) -> None:
        self._widget = widget

    def edit_code(
        self,
        *,
        initial_content: str,
        title: str,
        callback: Callable[[str], None],
        use_external: bool,
        declaration_type: type[Any] | None,
        code_data: dict[str, Any],
    ) -> None:
        editor_service = SimpleCodeEditorService(self._widget)
        editor_service.edit_code(
            initial_content=initial_content,
            title=title,
            callback=callback,
            use_external=use_external,
            declaration_type=declaration_type,
            code_data=code_data,
        )


@dataclass(frozen=True, slots=True)
class ManagerItemAccess:
    """Owns manager backing-list access, item codecs, and scope caching."""

    manager: Any
    scope_cache: dict[int, str]
    state_binding: ManagerStateBinding
    item_hooks: ManagerItemHooks

    @classmethod
    def from_manager(
        cls,
        manager: Any,
        scope_cache: dict[int, str],
    ) -> "ManagerItemAccess":
        binding = manager.STATE_BINDING
        if binding is None:
            raise NotImplementedError("Manager subclass must declare STATE_BINDING")

        hooks = manager.ITEM_HOOKS
        if not isinstance(hooks, ManagerItemHooks):
            raise TypeError(
                "ITEM_HOOKS must be ManagerItemHooks, "
                f"got {type(hooks).__name__}."
            )

        return cls(
            manager=manager,
            scope_cache=scope_cache,
            state_binding=binding,
            item_hooks=hooks,
        )

    def item_from_list_item(self, list_item: QListWidgetItem) -> Any:
        data = list_item.data(Qt.ItemDataRole.UserRole)
        return self.item_hooks.item_from_list_data(
            data,
            self.state_binding.items(self.manager),
        )

    def clear_scope_cache(self) -> None:
        self.scope_cache.clear()

    def scope_for_item(self, item: Any) -> str:
        item_id = id(item)
        if item_id not in self.scope_cache:
            self.scope_cache[item_id] = self.manager._get_scope_for_item(item) or ""
        return self.scope_cache[item_id]

    def list_item_scope_id(self, item: Any, index: int) -> Optional[str]:
        return self.manager._get_item_scope_id(item, index)

    def list_item_scope(self, item: Any, index: int) -> Optional[tuple[str, Any]]:
        item_type = self.manager.SCOPE_ITEM_TYPE
        if item_type is None:
            return None

        scope_id = self.list_item_scope_id(item, index)
        return (scope_id, item_type) if scope_id else None


SEGMENTS_ROLE = LAYOUT_ROLE

logger = logging.getLogger(__name__)

ManagerItemT = TypeVar("ManagerItemT")
ListUpdateContextT = TypeVar("ListUpdateContextT")


class _CombinedMeta(ABCMeta, type(QWidget)):
    """Combined metaclass for ABC + PySide6 QWidget."""


class AbstractManagerWidgetCodeDocumentDriver(WindowCodeDocumentDriver):
    """Expose manager-widget code mode through WindowManager code documents."""

    def __init__(self, widget: "AbstractManagerWidget") -> None:
        self._widget = widget

    def read_document(self, clean: bool = True) -> WindowCodeDocument:
        return WindowCodeDocument(
            title=self._widget.code_document_title(),
            source=self._widget.code_document_source(clean=clean),
            declaration_type=self._widget.CODE_EDITOR_PAYLOAD.declaration_type,
        )

    def validate_source(self, source: str) -> None:
        self._widget.validate_code_document_source(source)

    def writable(self) -> bool:
        return self._widget.code_document_writable()

    def apply_source(self, source: str) -> None:
        self._widget.apply_code_document_source(source)










class AbstractManagerWidget(
    QWidget,
    FlashMixin,
    AutoRegisterServiceMixin,
    ABC,
    metaclass=_CombinedMeta,
):
    """
    Abstract base class for item list manager widgets.

    Consolidates UI infrastructure and CRUD operations from PlateManagerWidget
    and PipelineEditorWidget using template method pattern.

    Subclasses MUST:
    1. Define TITLE, BUTTON_CONFIGS, PREVIEW_FIELD_CONFIGS, ACTION_REGISTRY class attributes
    2. Implement all abstract methods for item-specific behavior
    3. Call super().__init__(...) BEFORE subclass-specific state
    4. Call setup_ui() after subclass state is initialized

    Init Order (CRITICAL):
        1. Subclass-specific state initialization
        2. super().__init__(...) - creates base infrastructure (auto-processes PREVIEW_FIELD_CONFIGS)
        3. setup_ui() - create widgets
        4. setup_connections() - wire subclass-specific signals after setup_manager_connections()
    """

    # === Subclass MUST override these class attributes ===
    TITLE: str = "Manager"
    SERVICE_TYPE = ...  # Default: concrete subclasses auto-register using their own type
    BUTTON_CONFIGS: List[Tuple[str, str, str]] = []  # [(label, action_id, tooltip), ...]
    BUTTON_GRID_COLUMNS: int = 4  # Number of columns in button grid (0 = single row with all buttons)
    ACTION_REGISTRY: Dict[str, str] = {}  # action_id -> method_name
    DYNAMIC_ACTIONS: Dict[str, str] = {}  # action_id -> resolver_method_name (for toggles)
    ITEM_NAME_SINGULAR: str = "item"
    ITEM_NAME_PLURAL: str = "items"
    SELECTION_PAYLOAD_PROJECTION: ClassVar[SelectionPayloadProjection] = ItemIdSelectionPayloadProjection()
    SELECTION_CLEARED_PAYLOAD: ClassVar[str | None] = None
    SCOPE_ITEM_TYPE: ClassVar[ListItemType | None] = None
    STATE_BINDING: ClassVar[ManagerStateBinding | None] = None

    # === Declarative List Item Format Config ===
    # Type-safe configuration for list item display. See ListItemFormat dataclass.
    # Override in subclasses with ListItemFormat(...) instance.
    LIST_ITEM_FORMAT: Optional[ListItemFormat] = None

    # === Preview Formatting Strategy ===
    # Configuration for how preview fields are formatted and grouped.
    # Override in subclasses with FormattingConfig(...) instance or default_factory.
    PREVIEW_FORMATTING_CONFIG: FormattingConfig = field(default_factory=FormattingConfig)

    # === Declarative Item Hooks ===
    # Subclass declares remaining data-shaped list behavior here. Stateful manager
    # behavior such as backing storage and selection mutation is expressed through
    # nominal methods on the manager itself.
    ITEM_HOOKS: ManagerItemHooks = ManagerItemHooks()
    CODE_EDITOR_PAYLOAD: CodeEditorPayload = CodeEditorPayload()

    # Custom data role for scope border color (kept local to avoid delegate coupling)
    SCOPE_BORDER_ROLE = Qt.ItemDataRole.UserRole + 10

    # Status scrolling: enable marquee animation for long status messages
    ENABLE_STATUS_SCROLLING: bool = False

    # Common signals
    status_message = Signal(str)

    def code_document_title(self) -> str:
        """Return the current code-mode document title."""
        return self.CODE_EDITOR_PAYLOAD.title

    def code_document_source(self, clean: bool = True) -> str:
        """Return the current code-mode source, or empty when unsupported."""
        del clean
        return self.CODE_EDITOR_PAYLOAD.content

    def code_document_writable(self) -> bool:
        """Return whether code mode can currently mutate manager state."""
        return True

    def code_document_driver(self) -> WindowCodeDocumentDriver | None:
        """Return the code-document driver for managers with code-mode source."""
        if not self.code_document_source(clean=True):
            return None
        return AbstractManagerWidgetCodeDocumentDriver(self)

    def __init__(self, service_adapter: UiHostServices, color_scheme=None, parent=None):
        """
        Initialize base widget.

        Args:
            service_adapter: REQUIRED - provides async execution, dialogs, etc.
            color_scheme: Color scheme for styling (optional, uses service adapter if None)
            parent: Parent widget

        Subclass __init__ MUST follow this pattern:
            # 1. Subclass-specific state (BEFORE super().__init__)
            self.pipeline_steps = []
            self.selected_step = ""
            # ...

            # 2. Initialize base class (auto-processes PREVIEW_FIELD_CONFIGS)
            super().__init__(service_adapter, color_scheme, parent)

            # 3. Setup UI (AFTER subclass state is ready)
            self.setup_ui()
            self.setup_connections()  # Calls setup_manager_connections() plus subclass wiring
            self.update_button_states()
        """
        QWidget.__init__(self, parent)

        # CRITICAL: Manually trigger AutoRegisterServiceMixin registration
        # Qt's C++ classes don't call super().__init__(), so we need to do it explicitly
        from formbridge.services.service_registry import AutoRegisterServiceMixin
        if isinstance(self, AutoRegisterServiceMixin):
            self._register_with_service_registry()

        if service_adapter is None:
            raise ValueError("AbstractManagerWidget requires a service_adapter.")

        if color_scheme is None:
            color_scheme = service_adapter.get_current_color_scheme()

        # Core dependencies (REQUIRED)
        self.service_adapter = service_adapter
        self.color_scheme = color_scheme
        self.code_execution_workflow: ManagerCodeExecutionWorkflow = (
            NullManagerCodeExecutionWorkflow()
        )
        self.deletion_workflow: ManagerDeletionWorkflow = NullManagerDeletionWorkflow()

        # UI components (created in setup_ui)
        self.buttons: Dict[str, QPushButton] = {}
        self.manager_header = None
        self.item_list: Optional[ReorderableListWidget] = None

        # Per-update-cycle scope cache: item_id -> scope_id (cleared at start of each update)
        self._item_scope_cache: Dict[int, str] = {}
        self._pending_list_visual_scope_ids: dict[str, set[str]] = {}
        self._list_scope_visual_update_timer = QTimer(self)
        self._list_scope_visual_update_timer.setSingleShot(True)
        self._list_scope_visual_update_timer.timeout.connect(
            self._flush_list_scope_visual_updates
        )
        self._item_access = ManagerItemAccess.from_manager(self, self._item_scope_cache)
        self._list_visual_state = ManagerListVisualState(
            self,
            scope_border_role=self.SCOPE_BORDER_ROLE,
            item_access=self._item_access,
        )
        self._init_visual_update_mixin()  # Initialize VisualUpdateMixin state

        # Create the ObjectState-backed preview formatting service
        # Handle field(default_factory=FormattingConfig) pattern
        from dataclasses import Field
        if isinstance(self.PREVIEW_FORMATTING_CONFIG, Field):
            # Extract default_factory from Field and call it
            config = self.PREVIEW_FORMATTING_CONFIG.default_factory()
        elif callable(self.PREVIEW_FORMATTING_CONFIG):
            config = self.PREVIEW_FORMATTING_CONFIG()
        else:
            config = self.PREVIEW_FORMATTING_CONFIG
        self._preview_formatter = ObjectStatePreviewFormattingService(config)
        self._preview_field_formatter = ManagerPreviewFieldFormatter()
        self._field_formatter = self._preview_field_formatter.format_field
        self._signature_diff_fields = self._list_visual_state.signature_diff_fields
        self._scope_for_item = self._item_access.scope_for_item
        self._time_travel_binding = ManagerTimeTravelBinding(self, self._item_access)
        self._action_controller = ManagerActionController()
        self._selection_controller = ManagerSelectionController()
        self._reorder_controller = ManagerReorderController()
        self._status_presentation_strategy = DefaultStatusPresentationStrategy()
        self._status_scroll_timer: QTimer | None = None
        self._status_scroll_area: Any = None
        self._status_scroll_position = 0
        self._status_single_message_width = 0
        self._status_current_message = "Ready"

        ObjectStateRegistry.connect_listener(self._on_live_context_changed)
        self.destroyed.connect(self._disconnect_live_context_listener)

        self._time_travel_binding.connect()

    def get_item_insert_index(
        self,
        item: ManagerItemT,
        scope_key: str,
    ) -> Optional[int]:
        """Get the index at which to insert item during time-travel re-registration.

        Subclass can override to maintain correct ordering.
        Default: returns None (append to end).
        """
        return None

    # ========== Abstract Methods (Subclass MUST implement) ==========

    @abstractmethod
    def action_add(self) -> None:
        """
        Add item(s). Subclass owns flow (directory chooser vs dialog).

        PlateManager: Directory chooser, multi-select, add_plate_callback
        PipelineEditor: Dialog with FunctionStep selection
        """
        ...

    @abstractmethod
    def update_button_states(self) -> None:
        """
        Enable/disable buttons based on current state.

        PlateManager: Based on selection and orchestrator state (init/compile/run)
        PipelineEditor: Based on selection and current_plate
        """
        ...

    # === CRUD Hooks (declarative via ITEM_HOOKS where possible) ===

    def validate_delete(self, items: List[ManagerItemT]) -> bool:
        """Check if delete is allowed. Default: True. Override for restrictions."""
        return self.deletion_workflow.validate(items)

    def perform_delete(self, items: List[ManagerItemT]) -> None:
        """
        Remove items from internal list.

        PlateManager: Remove from self.plates, cleanup orchestrators
        PipelineEditor: Remove from self.pipeline_steps, update orchestrator
        """
        self.deletion_workflow.delete(items)

    @abstractmethod
    def show_item_editor(self, item: ManagerItemT) -> None:
        """
        Show editor for item.

        PlateManager: Open config window for plate orchestrator
        PipelineEditor: Open DualEditorWindow for step
        """
        ...

    # === List Update Hooks ===

    @abstractmethod
    def _format_item_content(
        self,
        item: ManagerItemT,
        index: int,
        context: ListUpdateContextT | None,
    ) -> StyledText | str:
        """Format item content for list display. Subclass must implement.

        May return StyledText with segments for per-field styling.
        """
        ...

    @abstractmethod
    def _get_list_item_tooltip(self, item: ManagerItemT) -> str:
        """
        Get tooltip for list item.

        PlateManager: return f"Status: {orchestrator.state.value}" or ""
        PipelineEditor: return self._create_step_tooltip(item)
        """
        ...

    def _get_list_item_extra_data(
        self,
        item: ManagerItemT,
        index: int,
    ) -> Dict[int, bool]:
        """
        Get extra UserRole+N data for list item (optional).

        Returns dict mapping role_offset to value.

        PlateManager: return {} (no extra data)
        PipelineEditor: return {1: not step.enabled}
        """
        return {}  # Default: no extra data

    def _get_list_placeholder(self) -> Optional[Tuple[str, str | None]]:
        """
        Get placeholder (text, data) when list should show placeholder.

        Return None if no placeholder needed.

        PlateManager: return None (no placeholder)
        PipelineEditor: return ("No plate selected...", None) if no orchestrator
        """
        return None  # Default: no placeholder

    def prepare_list_update(self) -> ListUpdateContextT | None:
        """
        Pre-update hook: normalize state, collect context.

        Returns context object passed to _format_item_content.

        PlateManager: return None
        PipelineEditor: normalize scope tokens, collect live context, return snapshot
        """
        return None  # Default: no context

    def _post_update_list(self) -> None:
        """
        Post-update hook: auto-select first if needed.

        PlateManager: auto-select first plate if no selection
        PipelineEditor: no-op
        """
        pass  # Default: no-op

    def _post_reorder(self) -> None:
        """Post-reorder hook. Override for additional cleanup (e.g., normalize tokens)."""
        pass

    # === Items Changed Hook ===

    def _emit_items_changed(self) -> None:
        """Emit manager-specific item-list changes."""
        pass

    # === Config Resolution Hook (subclass must implement) ===

    @abstractmethod
    def _get_scope_for_item(self, item: ManagerItemT) -> str:
        """Get scope_id for an item (for ObjectState lookup). Subclass must implement."""
        ...

    @abstractmethod
    def _get_item_scope_id(
        self,
        item: ManagerItemT,
        index: int,
    ) -> Optional[str]:
        """Return the ObjectState scope id represented by a list item."""
        ...

    def handle_button_action(self, action: str) -> None:
        """Dispatch a button action through the manager action controller."""
        self._action_controller.dispatch(self._action_operations(), action)

    def _action_operations(self) -> ManagerActionOperations:
        """Return the nominal operation port consumed by ManagerActionController."""
        if self.ACTION_REGISTRY or self.DYNAMIC_ACTIONS:
            raise NotImplementedError(
                "String-based ACTION_REGISTRY/DYNAMIC_ACTIONS are no longer supported; "
                "override _action_handlers() and _dynamic_action_handlers() with bound callables."
            )

        return ManagerActionOperations(
            code_editor=QtCodeEditorSurface(self),
            action_handlers=self._action_handlers(),
            dynamic_action_handlers=self._dynamic_action_handlers(),
            run_async=self.service_adapter.execute_async_operation,
            selected_items=self.get_selected_items,
            item_name_singular=self.ITEM_NAME_SINGULAR,
            item_name_plural=self.ITEM_NAME_PLURAL,
            show_error=self.service_adapter.show_error_dialog,
            validate_delete=self.validate_delete,
            perform_delete=self.perform_delete,
            update_item_list=self.update_item_list,
            emit_items_changed=self._emit_items_changed,
            emit_status=self.status_message.emit,
            show_item_editor=self.show_item_editor,
            validate_code_action=lambda: True,
            code_payload=self.CODE_EDITOR_PAYLOAD,
            pre_code_execution=self._pre_code_execution,
            patch_lazy_constructors=patch_lazy_constructors,
            migrate_code_namespace=self.handle_code_execution_error,
            validate_code_namespace=self.validate_executed_code,
            apply_code_namespace=self.apply_executed_code,
            post_code_execution=ObjectStateRegistry.increment_token,
        )

    def _action_handlers(self) -> Dict[str, ManagerActionHandler]:
        """Return bound action handlers keyed by button action id."""
        return {}

    def _dynamic_action_handlers(self) -> Dict[str, ManagerDynamicActionHandler]:
        """Return bound dynamic action resolvers keyed by button action id."""
        return {}

    def action_edit(self) -> None:
        """Edit the first selected item through the manager action controller."""
        self._action_controller.edit_selected(self._action_operations())

    def _handle_edited_code(self, code: str) -> None:
        """Execute edited code through the manager action controller."""
        self._action_controller.apply_edited_code(self._action_operations(), code)

    def validate_code_document_source(self, code: str) -> None:
        """Validate code-document source through the manager action controller."""
        self._action_controller.validate_edited_code(self._action_operations(), code)

    def apply_code_document_source(self, code: str) -> None:
        """Apply code-document source through the interactive code path."""
        self._handle_edited_code(code)

    def _pre_code_execution(self) -> None:
        """
        Pre-processing before code execution (optional hook).

        PlateManager: Open pipeline editor window
        PipelineEditor: No-op
        """
        pass

    def handle_code_execution_error(self, code: str, error: Exception, namespace: dict) -> Optional[dict]:
        """
        Handle code execution error, optionally returning migrated namespace.

        Return new namespace dict to continue, or None to re-raise the error.

        PipelineEditor: Handle old-format step constructors (group_by/variable_components)
        PlateManager: Return None (no migration support)
        """
        return self.code_execution_workflow.migration_namespace(code, error)

    def apply_executed_code(self, namespace: dict) -> bool:
        """
        Apply executed code namespace to widget state.

        Extract expected variables from namespace and update internal state.
        Return True if successful, False if required variables missing.

        PipelineEditor: Extract 'pipeline_steps', update self.pipeline_steps
        PlateManager: Extract 'plate_paths', 'pipeline_data', etc.
        """
        if self.code_execution_workflow.apply_namespace(namespace):
            return True
        logger.warning(f"{type(self).__name__}.apply_executed_code not implemented")
        return False

    def validate_executed_code(self, namespace: dict) -> bool:
        """Validate executed code namespace without changing widget state."""
        if self.code_execution_workflow.validate_namespace(namespace):
            return True
        logger.warning(f"{type(self).__name__}.validate_executed_code not implemented")
        return False

    def update_item_list(self) -> None:
        """
        Template: Update the item list with in-place optimization.

        Flow:
        1. Check for placeholder condition → show placeholder if needed
        2. Pre-update hook (collect context, normalize state)
        3. Update with optimization: in-place text update if structure unchanged
        4. Post-update hook (auto-select first if needed)
        5. Update button states
        """
        self._list_update_operations().update()

    def queue_list_scope_visual_update(
        self,
        scope_id: str,
        changed_paths: set[str] | None = None,
    ) -> None:
        """Queue a row-only visual refresh for one ObjectState-backed list item."""
        if not scope_id:
            return
        self._pending_list_visual_scope_ids.setdefault(scope_id, set()).update(
            changed_paths or set()
        )
        if not self._list_scope_visual_update_timer.isActive():
            self._list_scope_visual_update_timer.start(0)

    def _flush_list_scope_visual_updates(self) -> None:
        """Apply pending row-only manager-list refreshes in one Qt tick."""
        if not self._pending_list_visual_scope_ids:
            return
        changed_paths_by_scope = {
            scope_id: set(changed_paths)
            for scope_id, changed_paths in self._pending_list_visual_scope_ids.items()
        }
        scope_ids = set(changed_paths_by_scope)
        self._pending_list_visual_scope_ids.clear()
        refreshed = self._list_update_operations().refresh_scopes(
            scope_ids,
            changed_paths_by_scope,
        )
        if refreshed:
            self._visual_repaint()

    def _list_update_operations(
        self,
    ) -> ManagerListUpdateOperations[
        ManagerItemT,
        ListUpdateContextT | None,
        StyledText | str,
        ManagerItemT,
        str | None,
        bool,
    ]:
        """Return the nominal operation port consumed by ManagerListUpdater."""
        return ManagerListUpdateOperations(
            item_list=self.item_list,
            backing_items=self._item_access.state_binding.items(self),
            should_preserve_selection=lambda: self._item_access.item_hooks.should_preserve_selection(self),
            placeholder=self._get_list_placeholder,
            prepare_update=self.prepare_list_update,
            clear_scope_cache=self._item_access.clear_scope_cache,
            subscribed_scope_ids=self._list_visual_state.subscribed_scope_ids,
            scope_for_item=self._item_access.scope_for_item,
            cleanup_flash_subscriptions=self._list_visual_state.cleanup,
            clear_scope_to_list_item=self._list_visual_state.clear_scope_to_list_item,
            format_item=self._format_item_content,
            should_refresh_text_for_scope_change=self._should_refresh_list_item_text_for_scope_change,
            list_item_data_for=self._item_access.item_hooks.list_item_data_for,
            tooltip_for=self._get_list_item_tooltip,
            extra_data_for=self._get_list_item_extra_data,
            set_styling_roles=self._list_visual_state.set_item_styling_roles,
            refresh_styling_roles=self._list_visual_state.refresh_item_styling_roles,
            apply_scope_color=self._list_visual_state.apply_scope_color,
            subscribe_flash=self._list_visual_state.subscribe_flash,
            post_update=self._post_update_list,
            update_button_states=self.update_button_states,
        )

    def _should_refresh_list_item_text_for_scope_change(
        self,
        item: ManagerItemT,
        changed_paths: set[str],
    ) -> bool:
        """Return whether changed ObjectState paths affect declared row text."""
        del item
        item_format = self.LIST_ITEM_FORMAT
        if item_format is None:
            return True
        config = self._preview_formatter.config
        if config.show_active_configs or (
            item_format.append_signature_diff_fields and config.show_modified_fields
        ):
            return True

        display_paths = set(item_format.first_line)
        display_paths.update(item_format.preview_line)
        if item_format.detail_line_field:
            display_paths.add(item_format.detail_line_field)
        if not display_paths:
            return False

        return any(
            DottedFieldPath(display_path).intersects_path(changed_path)
            for changed_path in changed_paths
            for display_path in display_paths
        )

    def build_item_display_from_format(
        self,
        item: ManagerItemT,
        item_name: str,
        status_prefix: str = "",
        detail_line: str = "",
    ) -> 'StyledText':
        """Build StyledText using declarative LIST_ITEM_FORMAT config."""
        item_format = self.LIST_ITEM_FORMAT
        if item_format is None:
            return self._item_display_builder_build_multiline(
                item_name=item_name,
                segments=[],
                status_prefix=status_prefix,
                detail_line=detail_line,
                first_line_segments=[],
            )
        return self._item_display_builder_build_from_format(
            item=item,
            item_name=item_name,
            item_format=item_format,
            status_prefix=status_prefix,
            detail_line=detail_line,
        )

    def set_preview_config(self, config: FormattingConfig) -> None:
        """Apply one preview policy to formatting and layout, then refresh rows."""
        self._preview_formatter.config = config
        self.item_list.setWordWrap(config.wrap_lines)
        self.update_item_list()

    def window_navigation_driver(self) -> ListItemWindowNavigationDriver:
        """Bind generic list navigation to the existing selection owner."""
        return ListItemWindowNavigationDriver(
            select_item=lambda item_id: self._selection_controller.select_item_id(
                self._selection_operations(), item_id
            ),
            has_navigation_items=lambda: self.item_list.count() > 0,
            contains_item=lambda item_id: self._selection_controller.row_item_for_id(
                self._selection_operations(), item_id
            )
            is not None,
        )

    def get_selected_items(self) -> List[ManagerItemT]:
        """Get currently selected backing items."""
        return self._selection_controller.selected_items(
            self._selection_operations()
        )

    def _on_selection_changed(self) -> None:
        """Handle selection change with deselection prevention."""
        self._selection_controller.handle_selection_changed(
            self._selection_operations()
        )

    def _on_item_double_clicked(self, list_item: QListWidgetItem) -> None:
        """Handle list item double-click activation."""
        self._selection_controller.handle_item_activated(
            self._selection_operations(),
            list_item,
        )

    def _selection_operations(self) -> ManagerSelectionOperations:
        """Return the nominal operation port consumed by ManagerSelectionController."""
        return ManagerSelectionOperations(
            surface=QtManagerListSurface(
                self.item_list,
                lambda: self._item_access.state_binding.selection_signal(self),
            ),
            item_from_row_data=self._item_access.item_from_list_item,
            item_id=self._item_access.item_hooks.item_id,
            should_preserve_selection=lambda: self._item_access.item_hooks.should_preserve_selection(self),
            current_selection_id=lambda: self._item_access.state_binding.current_selection_id(self),
            set_selection_id=lambda item_id: self._item_access.state_binding.set_selection_id(self, item_id),
            selected_payload=self.SELECTION_PAYLOAD_PROJECTION.selected,
            cleared_payload=self.SELECTION_CLEARED_PAYLOAD,
            in_time_travel=lambda: self._time_travel_binding.in_time_travel,
            update_button_states=self.update_button_states,
            handle_item_activated=lambda item: self.action_edit(),
        )

    def _on_items_reordered(self, from_index: int, to_index: int) -> None:
        """Handle item reordering from drag/drop."""
        self._reorder_controller.handle_reordered(
            self._reorder_operations(),
            from_index,
            to_index,
        )

    def _reorder_operations(self) -> ManagerReorderOperations:
        """Return the nominal operation port consumed by ManagerReorderController."""
        return ManagerReorderOperations(
            list_widget=self.item_list,
            item_from_list_item=self._item_access.item_from_list_item,
            item_id=self._item_access.item_hooks.item_id,
            item_name_singular=self.ITEM_NAME_SINGULAR,
            item_name_plural=self.ITEM_NAME_PLURAL,
            reorder_items=self._handle_items_reordered,
            emit_items_changed=self._emit_items_changed,
            update_item_list=self.update_item_list,
            emit_status=self.status_message.emit,
        )

    def _handle_items_reordered(self, from_index: int, to_index: int) -> None:
        """Reorder backing list and call _post_reorder() hook."""
        items = self._item_access.state_binding.items(self)
        item = items.pop(from_index)
        items.insert(to_index, item)
        self._post_reorder()

    def setup_ui(self) -> None:
        """
        Create UI with QSplitter for resizable list/buttons layout.

        Uses VERTICAL orientation (list above buttons) to match current behavior.
        Subclass can override to add custom elements (e.g., PlateManager status scrolling).
        """
        ui_parts = setup_manager_widget_ui(
            owner=self,
            title=self.TITLE,
            color_scheme=self.color_scheme,
            enable_status_scrolling=self.ENABLE_STATUS_SCROLLING,
            button_configs=self.BUTTON_CONFIGS,
            on_action=self.handle_button_action,
            button_grid_columns=self.BUTTON_GRID_COLUMNS,
        )
        self.manager_header = ui_parts.manager_header
        self.item_list = ui_parts.item_list
        self.button_panel = ui_parts.button_panel
        self.buttons = self.button_panel.buttons

    def setup_manager_connections(self) -> None:
        """
        Setup base signal connections for list-manager widget events.

        Subclasses that expose their own setup_connections() should call this
        first, then wire subclass-specific signals.
        """
        # Selection changes
        self.item_list.itemSelectionChanged.connect(self._on_selection_changed)

        # Double-click
        self.item_list.itemDoubleClicked.connect(self._on_item_double_clicked)

        # Reordering
        self.item_list.items_reordered.connect(self._on_items_reordered)

        # Status messages
        self.status_message.connect(self.update_status)

    def on_time_travel_complete(self, dirty_states, triggering_scope):
        """Refresh list after time travel. Subclasses can override for custom reloads."""
        del dirty_states, triggering_scope
        self._time_travel_binding.refresh_after_time_travel(self)

    def update_status(self, message: str) -> None:
        """Update status label with optional auto-scrolling marquee."""
        manager_header = self.manager_header
        if manager_header is None:
            return
        status_label = manager_header.status_label
        status_scroll = manager_header.status_scroll

        presentation = self._status_presentation_strategy.present(
            StatusPresentationInput(message=message, context=self)
        )
        rendered_message = presentation.text
        self._status_current_message = rendered_message

        if not self.ENABLE_STATUS_SCROLLING or not status_scroll:
            status_label.setText(rendered_message)
            return

        self._render_scrolling_status_message(
            rendered_message=rendered_message,
            status_label=status_label,
            status_scroll=status_scroll,
        )

    def resizeEvent(self, event) -> None:
        """Handle resize to recalculate status scrolling."""
        super().resizeEvent(event)
        if not self.ENABLE_STATUS_SCROLLING:
            return
        manager_header = self.manager_header
        if manager_header is not None and manager_header.status_scroll:
            self.update_status(self._status_current_message)

    @property
    def has_list_navigation_items(self) -> bool:
        """Return whether list navigation can resolve item ids."""
        return self._list_visual_state.has_navigation_items

    def clear_list_visual_state(self) -> None:
        """Clear list flash subscriptions and navigation geometry."""
        self._list_visual_state.reset_context()

    def _visual_repaint(self) -> None:
        """Trigger single repaint after all items updated (VisualUpdateMixin)."""
        if self.item_list:
            self.item_list.update()

    def _execute_text_update(self) -> None:
        """Execute text/placeholder update (VisualUpdateMixin)."""
        self.update_item_list()

    def _on_live_context_changed(self) -> None:
        """Schedule unified visual update batching on live context changes."""
        self.queue_visual_update()

    def _disconnect_live_context_listener(self) -> None:
        """Disconnect from ObjectStateRegistry when widget is destroyed."""
        ObjectStateRegistry.disconnect_listener(self._on_live_context_changed)

    def closeEvent(self, event):
        """Ensure time travel callbacks are unregistered."""
        self._time_travel_binding.disconnect()
        self._list_visual_state.dispose()
        super().closeEvent(event)

    def _render_scrolling_status_message(
        self,
        *,
        rendered_message: str,
        status_label: QLabel,
        status_scroll: Any,
    ) -> None:
        status_label.setText(rendered_message)
        status_label.adjustSize()

        separator = "     "
        self._status_single_message_width = (
            status_label.fontMetrics().horizontalAdvance(
                f"{rendered_message}{separator}"
            )
        )

        label_width = status_label.width()
        scroll_width = status_scroll.viewport().width()

        if label_width > scroll_width:
            status_label.setText(
                f"{rendered_message}{separator}{rendered_message}{separator}"
            )
            status_label.adjustSize()

        self._restart_status_scrolling(
            status_label=status_label,
            status_scroll=status_scroll,
        )

    def _restart_status_scrolling(
        self,
        *,
        status_label: QLabel,
        status_scroll: Any,
    ) -> None:
        status_scroll.horizontalScrollBar().setValue(0)
        self._status_scroll_position = 0
        self._status_scroll_area = status_scroll

        if status_label.width() <= status_scroll.viewport().width():
            if self._status_scroll_timer is not None:
                self._status_scroll_timer.stop()
            return

        if self._status_scroll_timer is None:
            self._status_scroll_timer = QTimer(self)
            self._status_scroll_timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._status_scroll_timer.timeout.connect(self._auto_scroll_status)
        self._status_scroll_timer.start(50)

    def _auto_scroll_status(self) -> None:
        if self._status_scroll_area is None or self._status_scroll_timer is None:
            return
        scrollbar = self._status_scroll_area.horizontalScrollBar()
        max_scroll = scrollbar.maximum()

        if max_scroll == 0:
            self._status_scroll_timer.stop()
            return

        self._status_scroll_position += 2
        reset_point = self._status_single_message_width or (max_scroll / 2)
        if self._status_scroll_position >= reset_point:
            self._status_scroll_position = 0

        scrollbar.setValue(int(self._status_scroll_position))

    def _item_display_builder_build_from_format(
        self,
        *,
        item: object,
        item_name: str,
        item_format: ListItemFormat,
        status_prefix: str = "",
        detail_line: str = "",
    ) -> StyledText:
        scope_id = self._scope_for_item(item)
        state = ObjectStateRegistry.get_by_scope(scope_id)

        first_line_segments = self._preview_formatter.collect_and_render(
            state,
            list(item_format.first_line),
            item_format.formatters,
            self._field_formatter,
        )
        config = self._preview_formatter.config
        preview_paths = list(item_format.preview_line)
        if state is not None:
            if config.show_active_configs:
                preview_paths.extend(self._item_display_builder_discover_always_viewable_fields(state))
            if item_format.append_signature_diff_fields and config.show_modified_fields:
                existing_paths = (*item_format.first_line, *preview_paths)
                modified_paths = self._signature_diff_fields(item)
                preview_paths.extend(
                    path
                    for path in state.parameters
                    if path in modified_paths
                    and path != "name"
                    and not (
                        state.has_parameter_descendants(path)
                        and any(
                            child != path and DottedFieldPath(path).contains_path(child)
                            for child in (*existing_paths, *modified_paths)
                        )
                    )
                    and not any(
                        DottedFieldPath(existing).contains_path(path)
                        for existing in existing_paths
                    )
                )
            if not detail_line and item_format.detail_line_field:
                resolved_detail = state.get_resolved_value(item_format.detail_line_field)
                if resolved_detail is not None:
                    detail_line = str(resolved_detail)
        # Select paths before formatting so each field and group is rendered once.
        preview_segments = self._preview_formatter.collect_and_render(
            state,
            tuple(dict.fromkeys(preview_paths)),
            item_format.formatters,
            self._field_formatter,
        )

        styled = self._item_display_builder_build_multiline(
            item_name=item_name,
            segments=preview_segments,
            status_prefix=status_prefix,
            detail_line=detail_line if config.show_detail_line else "",
            first_line_segments=first_line_segments,
        )
        return styled

    def _item_display_builder_build_multiline(
        self,
        *,
        item_name: str,
        segments: list[PreviewSegment],
        status_prefix: str = "",
        detail_line: str = "",
        first_line_segments: list[PreviewSegment],
    ) -> StyledText:
        layout = StyledTextLayout(
            name=Segment(text=item_name, field_path="", asterisk_prefix=True),
            status_prefix=status_prefix,
            first_line_segments=self._item_display_builder_create_segments_with_grouping(
                first_line_segments
            ),
            detail_line=detail_line,
            preview_segments=self._item_display_builder_create_segments_with_grouping(
                segments,
                sep_before_first=" | ",
                asterisk_prefix=True,
            ),
            config_segments=[],
            multiline=True,
        )
        return StyledText(layout)

    def _item_display_builder_discover_always_viewable_fields(
        self,
        state: ObjectState,
    ) -> tuple[str, ...]:
        always_viewable = []
        seen = set()

        def add_field_path(field_path: str) -> None:
            if field_path in seen:
                return
            seen.add(field_path)
            always_viewable.append(field_path)

        container_paths = ("",) + tuple(
            path for path in state.parameters if state.has_parameter_descendants(path)
        )
        for path in container_paths:
            config_type = state.type_for_path(path)
            if not is_dataclass(config_type):
                continue

            is_enabled = True
            if is_enableable(config_type):
                enabled_field = Enableable.require_parameter_name()
                enabled_path = DottedFieldPath(path).child(enabled_field).value
                resolved_enabled = state.get_resolved_value(enabled_path)
                is_enabled = resolved_enabled is True
                if is_enabled:
                    add_field_path(enabled_path)
                    logger.debug(
                        "PREVIEW: Added enabled field %s for %s",
                        enabled_path,
                        config_type.__name__,
                    )

            registered_fields = self._item_display_builder_registered_always_viewable_fields(config_type)
            if not registered_fields:
                continue

            if not is_enabled:
                logger.debug(
                    "PREVIEW: Skipping always_viewable fields for %s - enabled=%s",
                    config_type.__name__,
                    resolved_enabled,
                )
                continue

            for field_name in registered_fields:
                full_path = DottedFieldPath(path).child(field_name).value
                add_field_path(full_path)
                logger.debug(
                    "PREVIEW: Added always_viewable field %s for %s",
                    full_path,
                    config_type.__name__,
                )

        return tuple(always_viewable)

    @staticmethod
    def _item_display_builder_registered_always_viewable_fields(config_type: object) -> tuple[str, ...] | None:
        for declaration_type in canonical_declaration_mro(config_type):
            registered_fields = ALWAYS_VIEWABLE_FIELDS_REGISTRY.get(declaration_type)
            if registered_fields is not None:
                return tuple(registered_fields)
        return None

    @staticmethod
    def _item_display_builder_create_segments_with_grouping(
        segments_list: list[PreviewSegment],
        sep_before_first: str | None = None,
        asterisk_prefix: bool = False,
    ) -> list[Segment]:
        result = []
        for index, (label, path, declared_separator) in enumerate(segments_list):
            if declared_separator is not None:
                sep_before = declared_separator
            elif index > 0:
                sep_before = sep_before_first
            else:
                sep_before = None
            result.append(
                Segment(
                    text=label,
                    field_path=path,
                    sep_before=sep_before,
                    asterisk_prefix=asterisk_prefix,
                )
            )
        return result
