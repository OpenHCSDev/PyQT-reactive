"""Tabbed configuration editor windows over ObjectState."""

from __future__ import annotations

import dataclasses
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import ClassVar, Generic, TypeVar, cast

from formbridge.forms.placeholder_wording import DEFAULT_WORDING, PlaceholderWording
from formbridge.forms.layout_constants import CURRENT_LAYOUT
from formbridge.services.code_editor_form_updater import CodeEditorFormUpdater
from formbridge.services.window_code_document import (
    PYTHON_MIME_TYPE,
    WindowCodeDocument,
    WindowCodeDocumentDriver,
    use_external_code_editor,
)
from objectstate import (
    DottedFieldPath,
    ObjectState,
    ObjectStateEditSession,
    ObjectStateRegistry,
    ObjectStateTransactionCheckpoint,
    patch_lazy_constructors,
)
from objectstate.lazy_factory import LazyDataclass, retain_only_authored_paths
from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pyqt_reactive.forms.parameter_form_manager import (
    FormManagerConfig,
    ParameterFormManager,
)
from pyqt_reactive.services.parameter_ops_service import ParameterOpsService
from pyqt_reactive.services.window_navigation import (
    RegisteredWindowNavigationRequest,
    WindowNavigationDriver,
    sole_owner,
)
from pyqt_reactive.theming import ColorScheme, WidgetTheme
from pyqt_reactive.widgets.editors.simple_code_editor import SimpleCodeEditorService
from pyqt_reactive.widgets.shared import (
    ActionTabbedWindowBody,
    ActionTabMaterialization,
    ActionTabSpec,
    DirtyWindowPresentation,
    FormWindowActionHeader,
    HeaderAction,
    HeaderActionGroup,
    ManagedStateRestorePolicy,
    create_scrollable_form_body,
)
from pyqt_reactive.widgets.shared.cancel_save_window import CancelSaveWindow
from pyqt_reactive.widgets.shared.clickable_help_components import (
    HelpButton,
    HelpContext,
)
from pyqt_reactive.widgets.shared.config_hierarchy_tree import (
    ConfigHierarchyTreeHelper,
)
from pyqt_reactive.widgets.shared.form_window_action_header import (
    HeaderActionGroupRole,
)
from typing import Any
from typing import Optional
from pyqt_reactive.widgets.shared.scrollable_form_mixin import ScrollTarget
from pyqt_reactive.widgets.shared.scrollable_form_mixin import ScrollViewport
from objectstate import StructuralFieldPath
from pyqt_reactive.widgets.shared.scrollable_form_mixin import ScrollableFormWindowNavigationDriver

logger = logging.getLogger(__name__)


ConfigT = TypeVar("ConfigT")


class ConfigDocumentFormat(ABC):
    """An application's Python source format for its configuration objects."""

    @abstractmethod
    def render(self, config: object, *, expected_config_type: type, clean_mode: bool) -> str:
        """Render ``config`` as reviewable source."""

    @abstractmethod
    def from_source(self, source: str, *, expected_config_type: type) -> object:
        """Read the config a source document declares."""


@dataclass(slots=True)
class ConfigEditSession(Generic[ConfigT]):
    """Own non-visual config edit state for ConfigWindow."""

    state: ObjectState
    original_config: ConfigT
    _object_session: ObjectStateEditSession[ConfigT] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._object_session = ObjectStateEditSession(
            state_provider=lambda: self.state,
            fallback_object=self.original_config,
            expected_type=self.config_class,
        )

    @property
    def config_class(self) -> type[ConfigT]:
        return type(self.original_config)

    def to_object(self) -> ConfigT:
        """Reconstruct the current config object from ObjectState storage."""
        return self._object_session.to_object()

    def to_code_document_object(self) -> ConfigT:
        """Reconstruct config while retaining only authored lazy field paths.

        Flattened ``ObjectState`` storage reconstructs every nested lazy
        dataclass so raw inheritance markers remain intact.  Clean code mode
        must not mistake those reconstructed containers for user-authored
        overrides, so project the object through ObjectState's authoritative
        signature-diff paths before serialization.
        """

        config = self.to_object()
        if not isinstance(config, LazyDataclass):
            return config
        return cast(
            ConfigT,
            retain_only_authored_paths(config, self.state.signature_diff_fields),
        )


class ConfigCodeDocumentDriver(WindowCodeDocumentDriver, Generic[ConfigT]):
    """Render and apply configuration source through the application's document format."""

    def __init__(
        self,
        *,
        document_format: ConfigDocumentFormat,
        title: str,
        config_type: type[ConfigT],
        current_config: Callable[[], ConfigT],
        apply_config: Callable[[ConfigT], None],
        before_read: Callable[[], None] | None = None,
        before_apply: Callable[[], None] | None = None,
    ) -> None:
        self._document_format = document_format
        self._title = title
        self._config_type = config_type
        self._current_config = current_config
        self._apply_config = apply_config
        self._before_read = before_read
        self._before_apply = before_apply

    def read_document(self, clean: bool = True) -> WindowCodeDocument:
        if self._before_read is not None:
            self._before_read()
        source = self._document_format.render(
            self._current_config(),
            expected_config_type=self._config_type,
            clean_mode=clean,
        )
        return WindowCodeDocument(
            title=self._title,
            source=source,
            mime_type=PYTHON_MIME_TYPE,
            declaration_type=self._config_type,
        )

    def validate_source(self, source: str) -> None:
        self._config_from_source(source)

    def apply_source(self, source: str) -> None:
        if self._before_apply is not None:
            self._before_apply()
        self._apply_config(self._config_from_source(source))

    def _config_from_source(self, source: str) -> ConfigT:
        with patch_lazy_constructors():
            return self._document_format.from_source(
                source,
                expected_config_type=self._config_type,
            )


@dataclass(frozen=True, slots=True)
class ConfigSaveParticipant:
    """Reversible external effect participating in a ConfigWindow save."""

    apply: Callable[[object], None]
    rollback: Callable[[object], None]


@dataclass(frozen=True, slots=True)
class ConfigWindowTabSpec:
    """One caller-owned config state and its persistence boundary."""

    state: ObjectState
    save_participant: ConfigSaveParticipant | None = None
    before_mutation: Callable[[], None] | None = None
    placeholder_wording: PlaceholderWording = DEFAULT_WORDING

    @property
    def label(self) -> str:
        return type(self.state.saved_object).__name__


@dataclass(slots=True)
class _ConfigEditorTabView:
    form_manager: ParameterFormManager
    tree_helper: ConfigHierarchyTreeHelper
    tree_widget: QTreeWidget
    content: QWidget
    actions: QWidget
    scroll_area: QWidget
    code_document_driver: ConfigCodeDocumentDriver


@dataclass(slots=True)
class _ConfigEditorTab:
    spec: ConfigWindowTabSpec
    state: ObjectState
    session: ConfigEditSession
    restore_policy: ManagedStateRestorePolicy
    state_changed_callback: Callable[[set[str]], None]
    help_button: HelpButton | None
    view: _ConfigEditorTabView | None = None

    def owns_field_path(self, field_path: str) -> bool:
        """Whether the path is, or lies under, a field of this tab's config.

        A config tab shows its whole ObjectState, and it is asked before its
        form is built, so it answers from the state's declared parameters.
        """

        return any(
            DottedFieldPath(parameter_path).contains_path(field_path)
            for parameter_path in self.state.parameters
        )

    def require_view(self) -> _ConfigEditorTabView:
        if self.view is None:
            raise RuntimeError(f"Config tab {self.spec.label} is not materialized.")
        return self.view

    @property
    def form_manager(self) -> ParameterFormManager:
        return self.require_view().form_manager

    @property
    def tree_helper(self) -> ConfigHierarchyTreeHelper:
        return self.require_view().tree_helper

    @property
    def tree_widget(self) -> QTreeWidget:
        return self.require_view().tree_widget

    @property
    def content(self) -> QWidget:
        return self.require_view().content

    @property
    def actions(self) -> QWidget:
        return self.require_view().actions

    @property
    def scroll_area(self) -> QWidget:
        return self.require_view().scroll_area

    @property
    def code_document_driver(self) -> ConfigCodeDocumentDriver:
        return self.require_view().code_document_driver


class _ActiveConfigCodeDocumentDriver(WindowCodeDocumentDriver):
    """Expose the selected config tab through the managed-window code API."""

    def __init__(self, active_driver: Callable[[], WindowCodeDocumentDriver]) -> None:
        self._active_driver = active_driver

    def read_document(self, clean: bool = True) -> WindowCodeDocument:
        return self._active_driver().read_document(clean=clean)

    def validate_source(self, source: str) -> None:
        self._active_driver().validate_source(source)

    def apply_source(self, source: str) -> None:
        self._active_driver().apply_source(source)


class ConfigWindowNavigationDriver(ScrollableFormWindowNavigationDriver):
    """Navigate fields through the config tab whose ObjectState owns them."""

    _owner: ConfigWindow

    def __init__(self, owner: ConfigWindow) -> None:
        super().__init__(owner)

    def accepts_field_path(
        self,
        request: RegisteredWindowNavigationRequest,
    ) -> bool:
        return self._tab_index(request) is not None

    def prepare(self, request: RegisteredWindowNavigationRequest) -> None:
        tab_index = self._tab_index(request)
        if tab_index is not None:
            self._owner._tab_body.set_current_index(tab_index)

    def _tab_index(
        self,
        request: RegisteredWindowNavigationRequest,
    ) -> int | None:
        field_path = request.field_path
        if field_path is None:
            return None

        scoped_indices = tuple(
            index
            for index, tab in enumerate(self._owner._tabs)
            if tab.state.scope_id == request.requested_scope_id
        )
        candidate_indices = scoped_indices or tuple(range(len(self._owner._tabs)))
        return sole_owner(
            tuple(
                index
                for index in candidate_indices
                if self._owner._tabs[index].owns_field_path(field_path)
            ),
            f"Field path {field_path!r} of config tab",
        )


class ConfigWindow(CancelSaveWindow):
    """Edit one or more configuration objects over ObjectState, one tab each.

    Each tab shows a field tree and a form for one config's ObjectState, with
    Reset and View Code actions; Save commits every tab in one transaction with
    each tab's save participant, and Cancel restores them. ``document_format``
    is the application's source format for View Code.
    """

    document_format: ClassVar[ConfigDocumentFormat]
    default_size: ClassVar[QSize] = QSize(650, 650)

    config_saved = Signal(object)
    config_cancelled = Signal()

    def __init__(
        self,
        tabs: tuple[ConfigWindowTabSpec, ...],
        color_scheme: ColorScheme | None = None,
        parent=None,
        scope_id: str | None = None,
        title_text: str | None = None,
    ) -> None:
        if not tabs:
            raise ValueError("ConfigWindow requires at least one config tab.")
        super().__init__(parent)

        self.scope_id = scope_id
        self.theme = WidgetTheme.from_optional(color_scheme)
        self._scope_accent_color = None
        self._base_window_title = title_text or f"Config {tabs[0].label}"
        self._action_header: FormWindowActionHeader | None = None
        self._tabs = [self._create_tab_model(spec) for spec in tabs]
        self._tab_body = ActionTabbedWindowBody(
            color_scheme=self.theme.scheme,
            parent=self,
        )
        self._tab_body.tab_materialization_failed.connect(self._on_tab_materialization_failed)

        for tab in self._tabs:
            self._tab_body.add_tab(
                ActionTabSpec(
                    label=tab.spec.label,
                    materialization_factory=partial(self._materialize_tab, tab),
                )
            )

        self.state = self.active_tab.state
        self.state_restore_policy = self.active_tab.restore_policy
        self._sync_tab_action_visibility()
        self._code_document_driver = _ActiveConfigCodeDocumentDriver(
            lambda: self.active_tab.code_document_driver
        )

        self.setup_ui()
        self._tab_body.current_changed.connect(self._on_tab_changed)
        self.connect_change_detection()
        self.detect_changes()
        logger.debug("Config window initialized with %d tab(s)", len(self._tabs))

    @property
    def active_tab(self) -> _ConfigEditorTab:
        return self._tabs[max(self._tab_body.current_index(), 0)]

    @property
    def form_manager(self) -> ParameterFormManager:
        return self.active_tab.form_manager

    @property
    def tree_widget(self) -> QTreeWidget:
        return self.active_tab.tree_widget

    @property
    def scroll_area(self):
        return self.active_tab.scroll_area

    def _create_tab_model(self, spec: ConfigWindowTabSpec) -> _ConfigEditorTab:
        state = spec.state
        config = state.saved_object
        config_type = type(config)
        session = ConfigEditSession(
            state=state,
            original_config=config,
        )
        restore_policy = ManagedStateRestorePolicy(propagate_descendants=not state.has_delegate)

        def state_changed(_fields: set[str]) -> None:
            self.detect_changes()

        state.on_state_changed(state_changed)
        return _ConfigEditorTab(
            spec=spec,
            state=state,
            session=session,
            restore_policy=restore_policy,
            state_changed_callback=state_changed,
            help_button=self._build_help_button(config_type),
        )

    def _materialize_tab(
        self,
        tab: _ConfigEditorTab,
    ) -> ActionTabMaterialization:
        state = tab.state
        spec = tab.spec
        session = tab.session
        config_type = type(state.saved_object)
        form_config = FormManagerConfig(
            parent=None,
            scope_id=self.scope_id,
            color_scheme=self.theme.scheme,
            scope_accent_color=self._scope_accent_color,
            before_mutation=spec.before_mutation,
            placeholder_wording=spec.placeholder_wording,
        )
        form_config.field_id = ""
        form_manager = ParameterFormManager(state=state, config=form_config)
        form_manager.form_build_failed.connect(partial(self._on_form_build_failed, tab))

        tree_helper = ConfigHierarchyTreeHelper()
        tree_widget = tree_helper.create_tree_from_root_dataclass(
            root_dataclass=config_type,
            form_manager=form_manager,
            state=state,
            strip_config_suffix=True,
            on_item_double_clicked=partial(
                self._on_tree_item_double_clicked,
                tree_helper,
                form_manager,
            ),
        )
        body_parts = create_scrollable_form_body(
            form_widget=form_manager,
            tree_widget=tree_widget,
            tree_initial_size=300,
            form_initial_size=700,
            parent=self,
        )

        code_document_driver = ConfigCodeDocumentDriver(
            document_format=self.document_format,
            title=f"View/Edit {config_type.__name__}",
            config_type=config_type,
            current_config=session.to_code_document_object,
            apply_config=partial(
                CodeEditorFormUpdater.update_form_from_instance,
                form_manager,
            ),
            before_read=partial(
                ParameterOpsService().refresh_with_live_context,
                form_manager,
            ),
            before_apply=spec.before_mutation,
        )
        actions = self._build_tab_actions(
            form_manager,
            code_document_driver,
        )
        tab.view = _ConfigEditorTabView(
            form_manager=form_manager,
            tree_helper=tree_helper,
            tree_widget=tree_widget,
            content=body_parts.body_widget,
            actions=actions,
            scroll_area=body_parts.scroll_area,
            code_document_driver=code_document_driver,
        )
        return ActionTabMaterialization(
            content=body_parts.body_widget,
            actions=actions,
        )

    def _on_form_build_failed(
        self,
        tab: _ConfigEditorTab,
        error: Exception,
    ) -> None:
        logger.error(
            "Failed to construct config tab %s: %s",
            tab.spec.label,
            error,
        )
        QMessageBox.critical(
            self,
            "Configuration Form Error",
            f"Failed to construct {tab.spec.label}:\n{error}",
        )
        self.reject()

    def _on_tab_materialization_failed(
        self,
        index: int,
        error: Exception,
    ) -> None:
        tab = self._tabs[index]
        logger.error(
            "Failed to materialize config tab %s: %s",
            tab.spec.label,
            error,
        )
        QMessageBox.critical(
            self,
            "Configuration Form Error",
            f"Failed to construct {tab.spec.label}:\n{error}",
        )
        self.reject()

    def _build_tab_actions(
        self,
        form_manager: ParameterFormManager,
        code_document_driver: ConfigCodeDocumentDriver,
    ) -> QWidget:
        actions = QWidget(self)
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        button_styles = self.theme.scheme.styles.generate_config_button_styles()

        reset_button = QPushButton("Reset")
        reset_button.clicked.connect(form_manager.reset_all_parameters)
        reset_button.setStyleSheet(button_styles["compact"])
        layout.addWidget(reset_button)

        code_button = QPushButton("View Code")
        code_button.clicked.connect(partial(self._view_code, code_document_driver))
        code_button.setStyleSheet(button_styles["compact"])
        layout.addWidget(code_button)

        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is not None:
                widget.setFixedHeight(CURRENT_LAYOUT.button_height)
        return actions

    def _build_help_button(self, config_type: type[object]) -> HelpButton | None:
        if not dataclasses.is_dataclass(config_type):
            return None
        help_button = HelpButton(
            help_context=HelpContext(
                help_target=config_type,
                color_scheme=self.theme.scheme,
                scope_accent_color=self._scope_accent_color,
                parent=self,
            ),
            text="Help",
        )
        help_button.setStyleSheet(
            self.theme.scheme.styles.generate_config_button_styles()["compact"]
        )
        help_button.setFixedHeight(CURRENT_LAYOUT.button_height)
        return help_button

    def form_managers(self) -> tuple[ParameterFormManager, ...]:
        return tuple(tab.view.form_manager for tab in self._tabs if tab.view is not None)

    def window_code_document_driver(self) -> WindowCodeDocumentDriver:
        return self._code_document_driver

    def window_navigation_driver(self) -> WindowNavigationDriver:
        return ConfigWindowNavigationDriver(self)

    def agent_save_managed_window(self, *, close_window: bool) -> None:
        self.save_config(close_window=close_window)

    def dirty_window_presentation(self) -> DirtyWindowPresentation:
        is_dirty = any(tab.state.is_raw_dirty for tab in self._tabs)
        has_signature_diff = any(bool(tab.state.signature_diff_fields) for tab in self._tabs)
        return DirtyWindowPresentation(
            window_title=self._base_window_title,
            header_text=self._base_window_title,
            save_label="Save",
            is_dirty=is_dirty,
            has_signature_diff=has_signature_diff,
            mark_save_label_dirty=False,
        )

    def detect_changes(self) -> None:
        has_changes = any(tab.state.is_raw_dirty for tab in self._tabs)
        if has_changes != self.dirty_state.has_changes:
            self.dirty_state.has_changes = has_changes
            self.changes_detected.emit(has_changes)
        else:
            self.apply_dirty_window_presentation()

    def setup_ui(self) -> None:
        self.setWindowTitle(self._base_window_title)
        self.setModal(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        active_tab_actions = self._tab_body.release_active_actions_widget()
        header = self.build_cancel_save_header(
            self.theme.scheme,
            title_text=self._base_window_title,
            save_label="Save",
            save_callback=self.save_config,
            other_groups=(
                HeaderActionGroup(
                    "group_title_companion",
                    tuple(
                        HeaderAction(f"tab_{index}_help", tab.help_button)
                        for index, tab in enumerate(self._tabs)
                        if tab.help_button is not None
                    ),
                    role=HeaderActionGroupRole.TITLE_COMPANION,
                ),
                HeaderActionGroup(
                    "group_auxiliary",
                    (HeaderAction("active_tab_actions", active_tab_actions),),
                    role=HeaderActionGroupRole.AUXILIARY,
                ),
            ),
        )
        self._action_header = header
        self._sync_tab_action_visibility()
        layout.addWidget(header)
        layout.addWidget(self._tab_body, 1)

        self.setStyleSheet(
            self.theme.scheme.styles.generate_config_window_style()
            + "\n"
            + self.theme.scheme.styles.generate_tree_widget_style()
        )
        if self.scope_id is not None:
            self.init_scope_border()

    def _on_tab_changed(self, _index: int) -> None:
        self._sync_tab_action_visibility()
        self.state = self.active_tab.state
        self.state_restore_policy = self.active_tab.restore_policy
        self.apply_scope_accent_styling()
        self.detect_changes()

    def _sync_tab_action_visibility(self) -> None:
        active_index = max(self._tab_body.current_index(), 0)
        for index, tab in enumerate(self._tabs):
            if tab.help_button is not None:
                tab.help_button.setVisible(index == active_index)
        if self._action_header is not None:
            self._action_header.refresh_layout()

    def _on_tree_item_double_clicked(
        self,
        tree_helper: ConfigHierarchyTreeHelper,
        form_manager: ParameterFormManager,
        item: QTreeWidgetItem,
        column: int,
    ) -> None:
        del column
        tree_helper.activate_item(
            item,
            scroll_to_section=self._scroll_to_section,
            field_for_class=partial(
                tree_helper.field_for_class_in_dataclass_instance,
                form_manager.object_instance,
            ),
        )

    def reset_to_defaults(self) -> None:
        self.active_tab.form_manager.reset_all_parameters()

    def save_config(self, *, close_window: bool = True) -> None:
        candidates: tuple[tuple[_ConfigEditorTab, object], ...] = ()
        previous_objects: dict[int, object] = {}
        attempted_participants: list[_ConfigEditorTab] = []
        committed: tuple[tuple[_ConfigEditorTab, object], ...] = ()
        state_checkpoints: list[tuple[ObjectState, ObjectStateTransactionCheckpoint]] = []
        transaction_started = False
        try:
            # Widget validation and authorization precede even reconstruction
            # cache changes, so a rejected save has no transaction side effects.
            for tab in self._tabs:
                if tab.view is not None:
                    tab.form_manager.validate_current_values()
            self.require_managed_state_mutation_allowed()

            states = list(ObjectStateRegistry.get_all())
            for tab in self._tabs:
                if all(state is not tab.state for state in states):
                    states.append(tab.state)
            state_checkpoints = [
                (state, ObjectStateTransactionCheckpoint.capture(state)) for state in states
            ]
            previous_objects = {id(tab): tab.state.saved_object for tab in self._tabs}
            transaction_started = True

            with ObjectStateRegistry.atomic_success(
                "save configuration",
                self.scope_id,
            ):
                candidates = tuple((tab, tab.session.to_object()) for tab in self._tabs)

                for tab, _config in candidates:
                    tab.state.mark_saved()

                committed = tuple((tab, tab.state.saved_object) for tab, _ in candidates)

                # External effects run only after every ObjectState exposes the
                # committed object (a saved global state is the saved global
                # config). Include the current
                # participant before invocation so its own partial apply is
                # compensated if it raises.
                for tab, config in committed:
                    participant = tab.spec.save_participant
                    if participant is None:
                        continue
                    attempted_participants.append(tab)
                    participant.apply(config)

        except Exception as error:
            rollback_errors: list[Exception] = []
            if transaction_started:
                # Compensate external effects first. ObjectState restoration
                # emits coherent change notifications, so those observers must
                # see the pre-transaction external and global world.
                for tab in reversed(attempted_participants):
                    participant = tab.spec.save_participant
                    if participant is None:
                        continue
                    try:
                        participant.rollback(previous_objects[id(tab)])
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                for state, checkpoint in state_checkpoints:
                    try:
                        checkpoint.restore(state)
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                ObjectStateRegistry.increment_token(notify=True)
            if rollback_errors:
                error.add_note(
                    "Configuration rollback also reported: "
                    + "; ".join(f"{type(item).__name__}: {item}" for item in rollback_errors)
                )
            logger.error("Failed to save configuration: %s", error, exc_info=True)
            QMessageBox.critical(
                self,
                "Save Error",
                f"Failed to save configuration:\n{error}",
            )
            return

        # The transaction and its history snapshot are committed. UI
        # notifications and window finalization must never drive compensation
        # against that durable boundary.
        for _tab, config in committed:
            try:
                self.config_saved.emit(config)
            except Exception:
                logger.exception("Post-commit config_saved observer failed")
        try:
            ObjectStateRegistry.increment_token(notify=True)
        except Exception:
            logger.exception("Post-commit ObjectState notification failed")
        try:
            if close_window:
                self.accept_committed_state()
            else:
                self.detect_changes()
        except Exception:
            logger.exception("Post-commit config window finalization failed")

    def _view_code(
        self,
        code_document_driver: ConfigCodeDocumentDriver | None = None,
    ) -> None:
        driver = code_document_driver or self.active_tab.code_document_driver
        try:
            document = driver.read_document()
            SimpleCodeEditorService(self).edit_code(
                initial_content=document.source,
                title=document.title,
                callback=driver.apply_source,
                use_external=use_external_code_editor(),
                declaration_type=document.declaration_type,
                code_data={"clean_mode": True},
            )
        except Exception as error:
            logger.error("Failed to view config code: %s", error, exc_info=True)
            QMessageBox.critical(
                self,
                "View Code Error",
                f"Failed to view code:\n{error}",
            )

    def require_managed_state_mutation_allowed(self) -> None:
        for tab in self._tabs:
            if tab.spec.before_mutation is not None:
                tab.spec.before_mutation()

    def restore_managed_state(self) -> None:
        for tab in self._tabs:
            tab.restore_policy.restore(tab.state)

    def before_managed_reject(self) -> None:
        self.config_cancelled.emit()

    def after_managed_reject(self) -> None:
        ObjectStateRegistry.increment_token()

    def apply_scope_accent_styling(self) -> None:
        super().apply_scope_accent_styling()
        accent_color = self.get_scope_accent_color()
        if not accent_color:
            return
        self.apply_commit_accent(self.theme.scheme, accent_color)
        tree_style = self.get_scope_tree_selection_stylesheet()
        for tab in self._tabs:
            if tree_style and tab.view is not None:
                tab.tree_widget.setStyleSheet(f"{tab.tree_widget.styleSheet()}\n{tree_style}")
            if tab.help_button is not None:
                tab.help_button.set_scope_accent_color(accent_color)

    def before_managed_close(self) -> None:
        for tab in self._tabs:
            tab.state.off_state_changed(tab.state_changed_callback)
            if tab.view is not None:
                tab.tree_helper.cleanup_subscriptions()

    def _scroll_to_section(self, field_name: str, flash: bool = True):
        """Scroll to a specific section or field in the form.

        Supports both:
        - Section names (e.g., 'path_planning_config') - scrolls to groupbox
        - Dotted paths (e.g., 'path_planning_config.well_filter') - scrolls to specific widget

        Args:
            field_name: The field name or dotted path to scroll to
            flash: If True, flash the target groupbox after scrolling
        """
        logger.info(f"🔍 Scrolling to section: {field_name}")

        if self.scroll_area is None:
            logger.warning("Scroll area not initialized; cannot navigate to section")
            return

        target, is_fallback = self._resolve_navigation_scroll_target(field_name)
        if target is None:
            self._resolve_scroll_target(field_name, warn_missing=True)
            return

        viewport = self._scroll_viewport()
        if self._target_is_visible_for_navigation(
            target,
            viewport,
            is_fallback=is_fallback,
        ):
            logger.info(f"✅ Target {field_name} already visible, skipping scroll")
        else:
            target_scroll = self._navigation_scroll_position(
                target,
                viewport,
                is_fallback=is_fallback,
            )
            viewport.vertical_scroll_bar.setValue(target_scroll)
            logger.info(f"✅ Scrolled to {field_name} (target_scroll={target_scroll})")

            # Invalidate flash overlay geometry cache after programmatic scroll
            from pyqt_reactive.animation import WindowFlashOverlay
            WindowFlashOverlay.invalidate_cache_for_widget(self)  # type: ignore[arg-type]

        if flash:
            self._flash_scroll_target(target)

    def _resolve_scroll_target(
        self,
        field_name: str,
        *,
        warn_missing: bool = True,
    ) -> Optional[ScrollTarget]:
        """Resolve a dotted form path to a concrete widget and section path."""
        path = DottedFieldPath(field_name)
        if not path.parts:
            return None
        current_manager = self.form_manager
        section_path = DottedFieldPath("")

        for i, part in enumerate(path.parent.parts):
            if part not in current_manager.nested_managers:
                inline_target = self._resolve_inline_dataclass_child_target(
                    field_path=path,
                    current_manager=current_manager,
                    section_path=section_path,
                    inline_field_name=part,
                )
                if inline_target is not None:
                    return inline_target
                if warn_missing:
                    logger.warning(f"❌ Part '{part}' not in nested_managers at depth {i}")
                return None
            current_manager = current_manager.nested_managers[part]
            section_path = section_path.child(part)

        leaf_name = path.field_name
        groupbox_widget = None
        target_widget = None

        if leaf_name in current_manager.nested_managers:
            nested_manager = current_manager.nested_managers[leaf_name]
            section_path = section_path.child(leaf_name)
            groupbox_widget = self.form_manager.form_tree.groupbox_for_prefix(section_path.value)
            if nested_manager.widgets:
                first_param_name = next(iter(nested_manager.widgets.keys()))
                target_widget = nested_manager.widgets[first_param_name]
        elif leaf_name in current_manager.widgets:
            target_widget = current_manager.widgets[leaf_name]
            inline_owner_target = self._resolve_inline_dataclass_owner_target(
                field_path=path,
                current_manager=current_manager,
                section_path=section_path,
                inline_field_name=leaf_name,
            )
            if inline_owner_target is not None:
                return inline_owner_target
        else:
            if warn_missing:
                logger.warning(f"❌ Leaf '{leaf_name}' not found in widgets or nested_managers")
            return None

        if target_widget is None:
            if warn_missing:
                logger.warning(f"⚠️ No target widget found for {field_name}")
            return None

        is_field = leaf_name in current_manager.widgets and leaf_name not in current_manager.nested_managers
        return ScrollTarget(
            field_name=field_name,
            leaf_name=leaf_name,
            section_path=section_path.value,
            target_widget=target_widget,
            groupbox_widget=groupbox_widget,
            current_manager=current_manager,
            is_field=is_field,
        )

    def _resolve_inline_dataclass_owner_target(
        self,
        *,
        field_path: DottedFieldPath,
        current_manager: Any,
        section_path: DottedFieldPath,
        inline_field_name: str,
    ) -> Optional[ScrollTarget]:
        """Resolve an inline dataclass owner path to its structural container."""
        from pyqt_reactive.widgets.structural_table import (
            resolve_inline_dataclass_structural_target,
        )

        inline_widget = current_manager.widgets.get(inline_field_name)
        if not isinstance(inline_widget, QWidget):
            return None

        inline_field_path = section_path.child(inline_field_name)
        structural_result = resolve_inline_dataclass_structural_target(
            inline_widget=inline_widget,
            inline_field_path=inline_field_path,
            display_path=field_path.value,
        )
        if structural_result is None:
            return None

        structural_target = structural_result.target
        return ScrollTarget(
            field_name=field_path.value,
            leaf_name=structural_result.child_field_name,
            section_path=inline_field_path.value,
            target_widget=structural_target.scroll_widget(),
            groupbox_widget=None,
            current_manager=current_manager,
            is_field=False,
            structural_flash_target=structural_target,
        )

    def _resolve_inline_dataclass_child_target(
        self,
        *,
        field_path: DottedFieldPath,
        current_manager: Any,
        section_path: DottedFieldPath,
        inline_field_name: str,
    ) -> Optional[ScrollTarget]:
        """Resolve a child field rendered inside an inline dataclass widget."""
        from pyqt_reactive.protocols import (
            ChildFieldNavigationTargetProvider,
        )
        from pyqt_reactive.widgets.structural_table import (
            resolve_inline_dataclass_structural_target,
        )
        from pyqt_reactive.widgets.shared.clickable_help_components import (
            InlineDataclassGroupBox,
        )

        inline_widget = current_manager.widgets.get(inline_field_name)
        if not isinstance(inline_widget, InlineDataclassGroupBox):
            return None

        inline_field_path = section_path.child(inline_field_name)
        structural_result = resolve_inline_dataclass_structural_target(
            inline_widget=inline_widget,
            inline_field_path=inline_field_path,
            display_path=field_path.value,
        )
        if structural_result is not None:
            structural_target = structural_result.target
            return ScrollTarget(
                field_name=field_path.value,
                leaf_name=structural_result.child_field_name,
                section_path=inline_field_path.value,
                target_widget=structural_target.scroll_widget(),
                groupbox_widget=None,
                current_manager=current_manager,
                is_field=False,
                structural_flash_target=structural_target,
            )

        structural_path = StructuralFieldPath.from_display_path(field_path.value)
        if structural_path is not None and structural_path.relative_path.segments:
            return None

        child_field_name = inline_field_path.direct_child_name(field_path)
        if child_field_name is None:
            return None
        target_widget: QWidget
        if isinstance(inline_widget, ChildFieldNavigationTargetProvider):
            child_widget = inline_widget.child_field_navigation_target(child_field_name)
            if not isinstance(child_widget, QWidget):
                return None
            target_widget = child_widget
        else:
            target_widget = inline_widget

        return ScrollTarget(
            field_name=field_path.value,
            leaf_name=child_field_name,
            section_path=inline_field_path.value,
            target_widget=target_widget,
            groupbox_widget=None,
            current_manager=current_manager,
            is_field=False,
        )

    def _resolve_nearest_ancestor_scroll_target(self, field_name: str) -> Optional[ScrollTarget]:
        """Resolve the nearest visible ancestor for a missing deep field path."""
        for ancestor_path in DottedFieldPath(field_name).parent.lineage:
            target = self._resolve_scroll_target(
                ancestor_path.value,
                warn_missing=False,
            )
            if target is not None:
                return target

        return None

    def _resolve_navigation_scroll_target(
        self,
        field_name: str,
    ) -> tuple[ScrollTarget | None, bool]:
        """Resolve a navigation target and whether it is an ancestor fallback."""

        target = self._resolve_scroll_target(field_name, warn_missing=False)
        if target is not None:
            return target, False
        return self._resolve_nearest_ancestor_scroll_target(field_name), True

    def _scroll_viewport(self) -> ScrollViewport:
        """Capture scroll-area geometry once for a navigation operation."""
        content_widget = self.scroll_area.widget()
        v_scroll_bar = self.scroll_area.verticalScrollBar()
        viewport_height = self.scroll_area.viewport().height()
        viewport_top = v_scroll_bar.value()
        return ScrollViewport(
            content_widget=content_widget,
            viewport_height=viewport_height,
            viewport_top=viewport_top,
            viewport_bottom=viewport_top + viewport_height,
            vertical_scroll_bar=v_scroll_bar,
        )

    def _target_sizing_widget(self, target: ScrollTarget) -> QWidget:
        """Use section groupboxes for section navigation and leaf widgets for fields."""
        if target.groupbox_widget is not None and not target.is_field:
            return target.groupbox_widget
        return target.target_widget

    def _target_bounds(self, widget: QWidget, viewport: ScrollViewport) -> tuple[int, int, int]:
        widget_pos = widget.mapTo(viewport.content_widget, widget.rect().topLeft())
        widget_height = widget.height()
        widget_top = widget_pos.y()
        return widget_top, widget_height, widget_top + widget_height

    def _target_visual_bounds(
        self,
        target: ScrollTarget,
        viewport: ScrollViewport,
    ) -> tuple[int, int, int]:
        if target.structural_flash_target is not None:
            rect = target.structural_flash_target.scroll_rect_in(viewport.content_widget)
            if rect is not None:
                return rect.y(), rect.height(), rect.y() + rect.height()
        return self._target_bounds(self._target_sizing_widget(target), viewport)

    def _target_is_fully_visible(self, target: ScrollTarget, viewport: ScrollViewport) -> bool:
        widget_top, _, widget_bottom = self._target_visual_bounds(target, viewport)
        return widget_top >= viewport.viewport_top and widget_bottom <= viewport.viewport_bottom

    def _target_is_visible_for_navigation(
        self,
        target: ScrollTarget,
        viewport: ScrollViewport,
        *,
        is_fallback: bool,
    ) -> bool:
        """Return whether navigation already has enough target context in view.

        Exact targets must be fully visible. A nearest-ancestor fallback is only
        a contextual approximation for a structural leaf that no longer exists,
        so any visible portion of that ancestor is sufficient and must not
        displace the user's current viewport.
        """

        if not is_fallback:
            return self._target_is_fully_visible(target, viewport)
        widget_top, widget_height, widget_bottom = self._target_visual_bounds(
            target,
            viewport,
        )
        return (
            widget_height > 0
            and widget_bottom > viewport.viewport_top
            and widget_top < viewport.viewport_bottom
        )

    def _navigation_scroll_position(
        self,
        target: ScrollTarget,
        viewport: ScrollViewport,
        *,
        is_fallback: bool,
    ) -> int:
        """Return the navigation position for an exact or contextual target."""

        if not is_fallback:
            target_scroll = self._target_scroll_position(target, viewport)
        else:
            widget_top, widget_height, widget_bottom = self._target_visual_bounds(
                target,
                viewport,
            )
            if widget_height >= viewport.viewport_height:
                if widget_bottom <= viewport.viewport_top:
                    target_scroll = widget_bottom - 1
                elif widget_top >= viewport.viewport_bottom:
                    target_scroll = widget_top - viewport.viewport_height + 1
                else:
                    target_scroll = viewport.viewport_top
            elif widget_top < viewport.viewport_top:
                target_scroll = widget_top
            elif widget_bottom > viewport.viewport_bottom:
                target_scroll = widget_bottom - viewport.viewport_height
            else:
                target_scroll = viewport.viewport_top

        scroll_bar = viewport.vertical_scroll_bar
        return max(scroll_bar.minimum(), min(target_scroll, scroll_bar.maximum()))

    def _target_scroll_position(self, target: ScrollTarget, viewport: ScrollViewport) -> int:
        if target.is_field:
            return self._field_scroll_position(target, viewport)
        return self._section_scroll_position(target, viewport)

    def _field_scroll_position(self, target: ScrollTarget, viewport: ScrollViewport) -> int:
        field_center = self._widget_center(target.target_widget, viewport)
        return max(0, field_center - viewport.viewport_height // 2)

    def _section_scroll_position(self, target: ScrollTarget, viewport: ScrollViewport) -> int:
        widget_top, widget_height, _ = self._target_visual_bounds(target, viewport)

        if widget_height >= viewport.viewport_height:
            logger.debug(
                f"📜 SCROLL: {target.field_name} taller than viewport, top-aligning: "
                f"widget_height={widget_height}, viewport_height={viewport.viewport_height}"
            )
            return widget_top

        widget_center = widget_top + widget_height // 2
        target_scroll = max(0, widget_center - viewport.viewport_height // 2)
        logger.debug(
            f"📜 SCROLL: {target.field_name} centering: widget_top={widget_top}, "
            f"widget_height={widget_height}, widget_center={widget_center}, "
            f"viewport_height={viewport.viewport_height}, target_scroll={target_scroll}"
        )
        return target_scroll

    def _widget_center(self, widget: QWidget, viewport: ScrollViewport) -> int:
        widget_top, widget_height, _ = self._target_bounds(widget, viewport)
        return widget_top + widget_height // 2

    def _flash_scroll_target(self, target: ScrollTarget) -> None:
        """Flash the resolved target locally after navigation."""
        if target.structural_flash_target is not None:
            target_key = target.field_name
            target.structural_flash_target.register_flash(self.form_manager, target_key)
            logger.info(
                f"⚡ FLASH_DEBUG: Calling queue_flash_local({target_key}) "
                f"on form_manager scope_id={self.form_manager.scope_id}"
            )
            self.form_manager.queue_flash_local(target_key)
            return
        if target.is_field:
            self.form_manager._queue_leaf_flash_for_path(target.field_name)
        elif target.section_path and target.field_name != target.section_path:
            self.form_manager._queue_leaf_flash_for_path(target.field_name)
        elif target.section_path:
            logger.info(
                f"⚡ FLASH_DEBUG: Calling queue_flash_local({target.section_path}) "
                f"on form_manager scope_id={self.form_manager.scope_id}"
            )
            self.form_manager.queue_flash_local(target.section_path)
        logger.debug(f"⚡ Flashed for {target.field_name} (local)")

    def select_and_scroll_to_field(self, field_path: str) -> None:
        """Public API for WindowManager navigation protocol.

        Scrolls to and highlights the specified field.
        This method name matches the protocol expected by WindowManager.focus_and_navigate().
        """
        self._scroll_to_section(field_path, flash=True)
