"""Visual synchronization authority for parameter form manager chrome."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Set

from objectstate import DottedFieldPath
from pyqt_reactive.forms.field_feedback import FieldFeedback
from pyqt_reactive.services.field_change_dispatcher import FieldChangeDispatcher, FieldChangeEvent


class ParameterFormChromeSync:
    """Synchronizes labels, groupboxes, provenance controls, and widget state."""

    def __init__(self, manager: Any) -> None:
        self.manager = manager
        self.field_editors: dict[str, FieldFeedback] = {}

    def changed_field_visuals(
        self,
        param_name: str,
        changed_paths: Set[str] | None = None,
        refreshed_compound_owner_paths: set[str] | None = None,
    ) -> None:
        refreshed_compound_owner_paths = refreshed_compound_owner_paths or set()
        self.update_label_styling(
            param_name,
            changed_paths,
            refresh_compound_semantics=(
                DottedFieldPath(self.manager.field_id).child(param_name).value not in refreshed_compound_owner_paths
            ),
        )
        self.update_owning_groupbox_dirty_marker()
        self.update_provenance_button_visibility()
        for field_name in self.manager.reset_buttons:
            self.manager._update_reset_button_styling(field_name)

    def enabled_field_visuals(self, value: Any) -> None:
        from python_introspect import Enableable

        self.manager._enabled_field_styling_service.on_enabled_field_changed(
            self.manager, Enableable.require_parameter_name(), value
        )

    def fields_materialized(self, field_names: Iterable[str]) -> None:
        """Apply existing chrome authorities to newly visible form fields."""
        manager = self.manager
        materialized_names = tuple(
            field_name
            for field_name in field_names
            if field_name in manager.widgets
        )
        if not materialized_names:
            return

        for field_name in materialized_names:
            manager._parameter_ops_service.refresh_single_placeholder(
                manager,
                field_name,
            )

        manager._enabled_field_styling_service.apply_materialized_enabled_styling(
            manager,
            (manager.widgets[field_name] for field_name in materialized_names),
        )

    def update_owning_groupbox_dirty_marker(self) -> None:
        from pyqt_reactive.protocols import DirtyMarkerSettable

        manager = self.manager
        groupbox = manager.form_tree.owning_groupbox(manager)
        if not isinstance(groupbox, DirtyMarkerSettable):
            return

        edit_state = manager.state.edit_state
        if manager.field_id:
            owner_path = DottedFieldPath(manager.field_id)
            has_dirty = owner_path.contains_any(edit_state.dirty_fields)
            has_sig_diff = owner_path.contains_any(edit_state.signature_diff_fields)
        else:
            has_dirty = bool(edit_state.dirty_fields)
            has_sig_diff = bool(edit_state.signature_diff_fields)

        groupbox.set_dirty_marker(has_dirty, has_sig_diff)

    def update_provenance_button_visibility(self) -> None:
        from pyqt_reactive.widgets.shared.clickable_help_components import GroupBoxWithHelp
        from pyqt_reactive.widgets.shared.clickable_help_components import ProvenanceButton

        groupbox = self.manager.form_tree.owning_groupbox(self.manager)
        if isinstance(groupbox, GroupBoxWithHelp):
            for widget in groupbox.title_layout.findChildren(ProvenanceButton):
                widget.setVisible(widget._has_provenance())
                break

    def refresh_source_line(self, param_name: str) -> None:
        """Update the label's source line (when worded) and hover tooltip provenance."""
        manager = self.manager
        if param_name in manager.labels:
            path = manager._object_state_path_for_field(param_name).value
            wording = manager.config.placeholder_wording
            label = manager.labels[param_name]
            label.set_source(wording.source(manager.state, path))
            tip = wording.tooltip(manager.state, path)
            if tip is not None:
                label.setToolTip(tip)

    def update_label_styling(
        self,
        param_name: str,
        changed_paths: Set[str] | None = None,
        *,
        refresh_compound_semantics: bool = True,
    ) -> None:
        from pyqt_reactive.widgets.shared.clickable_help_components import GroupBoxWithHelp
        from objectstate.time_travel_profile import TimeTravelProfiler

        manager = self.manager
        with TimeTravelProfiler.phase(
            "pyqt.chrome.update_label_styling",
            manager_field_id=manager.field_id,
            param_name=param_name,
        ):
            dotted_path = DottedFieldPath(manager.field_id).child(param_name)
            edit_state = manager.state.edit_state
            should_underline = dotted_path.contains_any(edit_state.signature_diff_fields)
            is_dirty = dotted_path.contains_any(edit_state.dirty_fields)

            if param_name in manager.labels:
                label = manager.labels[param_name]
                label.set_underline(should_underline)
                label.set_dirty_indicator(is_dirty)
                self.refresh_source_line(param_name)

            widget = manager.widgets.get(param_name)
            if isinstance(widget, GroupBoxWithHelp):
                widget.set_dirty_marker(is_dirty, should_underline)
            if refresh_compound_semantics:
                self._refresh_compound_widget_semantics(
                    widget,
                    self._compound_child_owner_paths(param_name, changed_paths),
                )

    def _compound_child_owner_paths(
        self,
        param_name: str,
        changed_paths: Set[str] | None,
    ) -> tuple[DottedFieldPath, ...] | None:
        if changed_paths is None:
            return None

        owner_path = DottedFieldPath(self.manager.field_id).child(param_name)
        child_paths: list[DottedFieldPath] = []
        seen: set[str] = set()
        for changed_path in changed_paths:
            if changed_path == owner_path.value:
                return None
            child_field = owner_path.direct_child_name(changed_path)
            if child_field is None:
                continue
            child_path = owner_path.child(child_field)
            if child_path.value not in seen:
                seen.add(child_path.value)
                child_paths.append(child_path)
        return tuple(child_paths)

    def _refresh_compound_widget_semantics(
        self,
        widget,
        child_owner_paths: tuple[DottedFieldPath, ...] | None,
    ) -> None:
        if child_owner_paths == ():
            return

        from pyqt_reactive.protocols.widget_protocols import (
            ChildFieldChromeRefreshable,
            ChildFieldSemanticChromeRefreshable,
        )
        from objectstate.time_travel_profile import TimeTravelProfiler

        with TimeTravelProfiler.phase(
            "pyqt.chrome.refresh_compound_widget_semantics",
            manager_field_id=self.manager.field_id,
            widget_type=type(widget).__qualname__ if widget is not None else None,
        ):
            if isinstance(widget, ChildFieldChromeRefreshable):
                widget.refresh_child_field_chrome(child_owner_paths)
            if isinstance(widget, ChildFieldSemanticChromeRefreshable):
                semantic_owner_paths = widget.child_field_semantic_owner_paths()
                if child_owner_paths is not None:
                    child_owner_path_set = set(child_owner_paths)
                    semantic_owner_paths = tuple(
                        owner_path
                        for owner_path in semantic_owner_paths
                        if owner_path in child_owner_path_set
                    )
                for child_owner_path in semantic_owner_paths:
                    widget.refresh_child_field_semantics(
                        child_owner_path,
                        self.manager.state.subfield_semantics(child_owner_path),
                    )

    def state_changed(self) -> None:
        for param_name in set(self.manager.labels) | set(self.manager.widgets):
            self.update_label_styling(param_name)

        for nested_manager in self.manager.nested_managers.values():
            nested_manager.chrome_sync.state_changed()

    def state_changed_for_paths(
        self,
        paths: Set[str],
        refreshed_compound_owner_paths: set[str] | None = None,
    ) -> None:
        """Refresh dirty/signature chrome for the ObjectState paths that changed."""
        manager = self.manager
        refreshed_compound_owner_paths = (
            refreshed_compound_owner_paths
            if refreshed_compound_owner_paths is not None
            else set()
        )
        refreshed_fields: set[str] = set()
        manager_path = DottedFieldPath(manager.field_id)

        for path in paths:
            field_path = DottedFieldPath(path)
            owner_field = manager_path.direct_child_name(field_path)
            if owner_field is not None:
                refreshed_fields.add(owner_field)

            if field_path.parent == manager_path:
                refreshed_fields.add(field_path.field_name)

        for param_name in refreshed_fields:
            owner_path = DottedFieldPath(manager.field_id).child(param_name).value
            refresh_compound_semantics = owner_path not in refreshed_compound_owner_paths
            refreshed_compound_owner_paths.add(owner_path)
            self.update_label_styling(
                param_name,
                paths,
                refresh_compound_semantics=refresh_compound_semantics,
            )

        self.update_owning_groupbox_dirty_marker()
        self.update_provenance_button_visibility()
        for field_name in refreshed_fields & set(manager.reset_buttons):
            manager._update_reset_button_styling(field_name)

        for nested_manager, nested_paths in manager.form_tree.child_managers_for_paths(manager, paths):
            nested_manager.chrome_sync.state_changed_for_paths(
                nested_paths,
                refreshed_compound_owner_paths,
            )

    def update_groupbox_dirty_markers(
        self,
        dirty_prefixes: set[str],
        sig_diff_prefixes: set[str] | None = None,
    ) -> None:
        from pyqt_reactive.protocols import DirtyMarkerSettable

        sig_diff_prefixes = sig_diff_prefixes or set()

        for _, nested_manager, groupbox in self.manager.form_tree.direct_child_groupboxes():
            if not isinstance(groupbox, DirtyMarkerSettable):
                continue
            prefix = nested_manager.field_id
            groupbox.set_dirty_marker(
                prefix in dirty_prefixes,
                prefix in sig_diff_prefixes,
            )

        for nested_manager in self.manager.nested_managers.values():
            nested_manager.chrome_sync.update_groupbox_dirty_markers(
                dirty_prefixes, sig_diff_prefixes
            )

    def refresh_field_in_tree(self, field_name: str) -> None:
        if field_name in self.manager.widgets:
            self.manager._parameter_ops_service.refresh_single_placeholder(self.manager, field_name)
        for nested_manager in self.manager.nested_managers.values():
            nested_manager.chrome_sync.refresh_field_in_tree(field_name)

    def refresh_widgets_from_state(self, paths: set[str] | None = None) -> None:
        """Explicit restore replaces targeted drafts; ordinary notifications do not."""
        from pyqt_reactive.protocols.widget_protocols import ValueSettable

        manager = self.manager
        parameters = manager.state.edit_state.parameters
        for param_name, widget in manager.widgets.items():
            if isinstance(widget, ValueSettable):
                dotted_path = DottedFieldPath(manager.field_id).child(param_name).value
                if dotted_path in parameters and (paths is None or dotted_path in paths):
                    self.field_editors[param_name].clear_feedback()
                    value = parameters.get(dotted_path)
                    manager._widget_service.overwrite_widget_value(widget, value, param_name, False, manager)

        for nested_manager in manager.nested_managers.values():
            nested_manager.chrome_sync.refresh_widgets_from_state(paths)

    def refresh_widgets_for_paths(self, paths: Set[str]) -> set[str]:
        """Refresh value widgets and inherited placeholders for exact ObjectState paths."""
        from pyqt_reactive.protocols.widget_protocols import (
            RawResolvedValueSettable,
            ResolvedValuePreviewSettable,
            ValueSettable,
        )
        from objectstate.time_travel_profile import TimeTravelProfiler

        manager = self.manager
        parameters = manager.state.edit_state.parameters
        manager_path = DottedFieldPath(manager.field_id)
        missing = object()
        refreshed_container_paths: set[str] = set()
        refreshed_compound_owner_paths: set[str] = set()

        with TimeTravelProfiler.phase(
            "pyqt.chrome.refresh_widgets_local",
            manager_field_id=manager.field_id,
            paths=len(paths),
            widgets=len(manager.widgets),
        ):
            for path in paths:
                field_path = DottedFieldPath(path)
                owner_field = manager_path.direct_child_name(field_path)
                if owner_field in manager.widgets and self.field_editors[owner_field].refused:
                    continue
                if owner_field is not None:
                    owner_path = manager_path.child(owner_field).value
                    if owner_path != path and owner_path not in refreshed_container_paths:
                        owner_widget = manager.widgets.get(owner_field)
                        raw_value = parameters.get(owner_path, missing)
                        with TimeTravelProfiler.phase(
                            "pyqt.chrome.resolve_owner_value",
                            manager_field_id=manager.field_id,
                            owner_field=owner_field,
                        ):
                            resolved_value = manager.state.get_resolved_value(owner_path)
                        combined_update = (
                            raw_value is not missing
                            and raw_value != resolved_value
                            and isinstance(owner_widget, RawResolvedValueSettable)
                        )
                        if combined_update:
                            with TimeTravelProfiler.phase(
                                "pyqt.chrome.update_owner_raw_resolved_value",
                                manager_field_id=manager.field_id,
                                owner_field=owner_field,
                            ):
                                owner_widget.set_raw_value_with_resolved_preview(
                                    raw_value,
                                    resolved_value,
                                )
                        elif isinstance(owner_widget, ValueSettable):
                            if raw_value is not missing:
                                with TimeTravelProfiler.phase(
                                    "pyqt.chrome.update_owner_widget_value",
                                    manager_field_id=manager.field_id,
                                    owner_field=owner_field,
                                ):
                                    manager._widget_service.update_widget_value(
                                        owner_widget,
                                        raw_value,
                                        owner_field,
                                        True,
                                        manager,
                                    )
                        if (
                            not combined_update
                            and isinstance(owner_widget, ResolvedValuePreviewSettable)
                        ):
                            if raw_value is missing or raw_value != resolved_value:
                                with TimeTravelProfiler.phase(
                                    "pyqt.chrome.update_owner_resolved_preview",
                                    manager_field_id=manager.field_id,
                                    owner_field=owner_field,
                                ):
                                    owner_widget.set_resolved_value_preview(resolved_value)
                        if owner_widget is not None:
                            self._refresh_compound_widget_semantics(
                                owner_widget,
                                self._compound_child_owner_paths(owner_field, paths),
                            )
                            refreshed_container_paths.add(owner_path)
                            refreshed_compound_owner_paths.add(owner_path)

                if field_path.parent == manager_path:
                    leaf_field = field_path.field_name
                    widget = manager.widgets.get(leaf_field)
                    if isinstance(widget, ValueSettable):
                        value = parameters.get(path, missing)
                        if value is not missing:
                            skip_context_behavior = value is None
                            manager._widget_service.update_widget_value(
                                widget,
                                value,
                                leaf_field,
                                skip_context_behavior,
                                manager,
                            )
                            if value is None:
                                manager._parameter_ops_service.refresh_single_placeholder(
                                    manager,
                                    leaf_field,
                                )

        with TimeTravelProfiler.phase(
            "pyqt.chrome.refresh_widgets_children",
            manager_field_id=manager.field_id,
            child_managers=len(manager.nested_managers),
        ):
            for nested_manager, nested_paths in manager.form_tree.child_managers_for_paths(manager, paths):
                refreshed_compound_owner_paths.update(
                    nested_manager.chrome_sync.refresh_widgets_for_paths(nested_paths)
                    or set()
                )

        return refreshed_compound_owner_paths

    def dispatch_reset(self, param_name: str) -> None:
        dotted_path = DottedFieldPath(self.manager.field_id).child(param_name).value
        reset_value = self.manager.state.edit_state.parameters.get(dotted_path)
        event = FieldChangeEvent(param_name, reset_value, self.manager, is_reset=True)
        FieldChangeDispatcher.instance().dispatch(event)
