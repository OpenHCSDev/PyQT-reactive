"""List update pipeline for AbstractManagerWidget."""

import logging
from dataclasses import dataclass
from typing import Callable, Generic, Optional, TypeVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from pyqt_reactive.widgets.mixins import preserve_selection_during_update
from pyqt_reactive.widgets.shared.list_item_delegate import OBJECT_STATE_PATH_ROLE

logger = logging.getLogger(__name__)

ListItemT = TypeVar("ListItemT")
UpdateContextT = TypeVar("UpdateContextT")
DisplayTextT = TypeVar("DisplayTextT")
ListItemDataT = TypeVar("ListItemDataT")
PlaceholderDataT = TypeVar("PlaceholderDataT")
RoleValueT = TypeVar("RoleValueT")


@dataclass(frozen=True)
class ManagerListUpdateOperations(
    Generic[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ]
):
    """Nominal operation port consumed by ManagerListUpdater."""

    item_list: QListWidget
    backing_items: list[ListItemT]
    should_preserve_selection: Callable[[], bool]
    placeholder: Callable[[], Optional[tuple[str, PlaceholderDataT]]]
    prepare_update: Callable[[], UpdateContextT]
    clear_scope_cache: Callable[[], None]
    subscribed_scope_ids: Callable[[], set[str]]
    scope_for_item: Callable[[ListItemT], str]
    cleanup_flash_subscriptions: Callable[[], None]
    clear_scope_to_list_item: Callable[[], None]
    format_item: Callable[[ListItemT, int, UpdateContextT], DisplayTextT]
    should_refresh_text_for_scope_change: Callable[[ListItemT, set[str]], bool]
    list_item_data_for: Callable[[ListItemT, int], ListItemDataT]
    tooltip_for: Callable[[ListItemT], str]
    extra_data_for: Callable[[ListItemT, int], dict[int, RoleValueT]]
    set_styling_roles: Callable[[QListWidgetItem, DisplayTextT, ListItemT], None]
    refresh_styling_roles: Callable[[QListWidgetItem, ListItemT], None]
    apply_scope_color: Callable[[QListWidgetItem, ListItemT, int], None]
    subscribe_flash: Callable[[ListItemT, QListWidgetItem, str], None]
    post_update: Callable[[], None]
    update_button_states: Callable[[], None]

    def _scopes_changed(self, current_count: int, subscribed_scope_ids: set[str]) -> bool:
        if current_count != len(self.backing_items) or current_count == 0:
            return True
        current_scope_ids = {self.scope_for_item(item) for item in self.backing_items}
        changed = current_scope_ids != subscribed_scope_ids
        logger.debug(
            "FLASH_DEBUG: count=%s, current_scopes=%s, subscribed_scopes=%s, items_changed=%s",
            current_count,
            current_scope_ids,
            subscribed_scope_ids,
            changed,
        )
        return changed

    def _can_update_in_place(self, current_count: int, subscribed_scope_ids: set[str]) -> bool:
        return (
            current_count == len(self.backing_items)
            and current_count > 0
            and not self._scopes_changed(current_count, subscribed_scope_ids)
            and all(
                not (row_scope := self.item_list.item(index).data(OBJECT_STATE_PATH_ROLE))
                or row_scope == self.scope_for_item(item)
                for index, item in enumerate(self.backing_items)
            )
        )

    def update(self) -> None:
        """Run the list-widget update phases for a manager widget."""
        if self._show_placeholder_if_needed():
            return

        update_context = self.prepare_update()
        self.clear_scope_cache()

        preserve_selection_during_update(
            self.item_list,
            self.should_preserve_selection,
            lambda: self._update_items(update_context),
        )
        self.update_button_states()

    def _show_placeholder_if_needed(self) -> bool:
        placeholder = self.placeholder()
        if placeholder is None:
            return False

        self.item_list.clear()
        text, data = placeholder
        placeholder_item = QListWidgetItem(text)
        placeholder_item.setData(Qt.ItemDataRole.UserRole, data)
        self.item_list.addItem(placeholder_item)
        self.update_button_states()
        return True

    def _update_items(self, update_context: UpdateContextT) -> None:
        current_count = self.item_list.count()
        subscribed_scope_ids = self.subscribed_scope_ids()
        if self._can_update_in_place(current_count, subscribed_scope_ids):
            self._update_existing_items(update_context)
        else:
            self._rebuild_items(update_context)
        self.post_update()

    def refresh_scopes(
        self,
        scope_ids: set[str],
        changed_paths_by_scope: dict[str, set[str]] | None = None,
    ) -> bool:
        """Refresh visual roles for existing rows addressed by ObjectState scope."""
        if not scope_ids:
            return False
        if self.placeholder() is not None:
            self.update()
            return True

        update_context = self.prepare_update()
        refreshed = False
        for index, item_obj in enumerate(self.backing_items):
            scope_id = self.scope_for_item(item_obj)
            if scope_id not in scope_ids:
                continue
            list_item = self.item_list.item(index)
            if list_item is None:
                continue
            self._refresh_list_item(
                list_item,
                item_obj,
                index,
                update_context,
                changed_paths=(
                    changed_paths_by_scope.get(scope_id, set())
                    if changed_paths_by_scope is not None
                    else set()
                ),
            )
            refreshed = True

        if refreshed:
            self.update_button_states()
        return refreshed

    def _update_existing_items(self, update_context: UpdateContextT) -> None:
        for index, item_obj in enumerate(self.backing_items):
            list_item = self.item_list.item(index)
            if list_item is None:
                continue
            self._refresh_list_item(list_item, item_obj, index, update_context)
            scope_id = self.scope_for_item(item_obj)
            if scope_id and scope_id not in self.subscribed_scope_ids():
                self.subscribe_flash(item_obj, list_item, scope_id)

    def _rebuild_items(self, update_context: UpdateContextT) -> None:
        self.cleanup_flash_subscriptions()
        self.clear_scope_to_list_item()
        # Transfer surviving Qt rows instead of reconstructing their local view state.
        retained_rows = {}
        for row_index in reversed(range(self.item_list.count())):
            row = self.item_list.takeItem(row_index)
            scope_id = row.data(OBJECT_STATE_PATH_ROLE)
            if scope_id:
                retained_rows[scope_id] = row

        for index, item_obj in enumerate(self.backing_items):
            display_text = self.format_item(item_obj, index, update_context)
            scope_id = self.scope_for_item(item_obj)
            list_item = retained_rows.pop(scope_id, None)
            if list_item is None:
                list_item = QListWidgetItem(display_text)
            else:
                list_item.setText(display_text)
            self._apply_item_roles(list_item, item_obj, index, display_text)
            self.item_list.addItem(list_item)
            self.subscribe_flash(item_obj, list_item, scope_id)

    def _refresh_list_item(
        self,
        list_item: QListWidgetItem,
        item_obj: ListItemT,
        index: int,
        update_context: UpdateContextT,
        *,
        changed_paths: set[str] | None = None,
    ) -> None:
        if changed_paths and not self.should_refresh_text_for_scope_change(
            item_obj,
            changed_paths,
        ):
            self.refresh_styling_roles(list_item, item_obj)
            self.apply_scope_color(list_item, item_obj, index)
            return

        display_text = self.format_item(item_obj, index, update_context)
        text_changed = list_item.text() != display_text
        if text_changed:
            list_item.setText(display_text)
        self._apply_item_roles(
            list_item,
            item_obj,
            index,
            display_text,
            update_tooltip=text_changed,
        )

    def _apply_item_roles(
        self,
        list_item: QListWidgetItem,
        item_obj: ListItemT,
        index: int,
        display_text: DisplayTextT,
        *,
        update_tooltip: bool = True,
    ) -> None:
        _set_item_data_if_changed(
            list_item,
            Qt.ItemDataRole.UserRole,
            self.list_item_data_for(item_obj, index),
        )
        if update_tooltip:
            tooltip = self.tooltip_for(item_obj)
            if list_item.toolTip() != tooltip:
                list_item.setToolTip(tooltip)
        for role_offset, value in self.extra_data_for(item_obj, index).items():
            _set_item_data_if_changed(
                list_item,
                Qt.ItemDataRole.UserRole + role_offset,
                value,
            )
        self.set_styling_roles(list_item, display_text, item_obj)
        self.apply_scope_color(list_item, item_obj, index)


def _set_item_data_if_changed(
    list_item: QListWidgetItem,
    role: int,
    value: RoleValueT,
) -> None:
    if list_item.data(role) != value:
        list_item.setData(role, value)
