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


def manager_list_update_snapshot_expected_count(backing_items: list[ListItemT]) -> int:
    return len(backing_items)


def manager_list_update_snapshot_scopes_changed(backing_items: list[ListItemT], current_count: int, subscribed_scope_ids: set[str], operations: ManagerListUpdateOperations[
            ListItemT,
            UpdateContextT,
            DisplayTextT,
            ListItemDataT,
            PlaceholderDataT,
            RoleValueT,
        ]) -> bool:
    if current_count != manager_list_update_snapshot_expected_count(backing_items) or current_count == 0:
        return True
    current_scope_ids = {operations.scope_for_item(item) for item in backing_items}
    changed = current_scope_ids != subscribed_scope_ids
    logger.debug(
        "FLASH_DEBUG: count=%s, current_scopes=%s, subscribed_scopes=%s, items_changed=%s",
        current_count,
        current_scope_ids,
        subscribed_scope_ids,
        changed,
    )
    return changed


def manager_list_update_snapshot_can_update_in_place(backing_items: list[ListItemT], current_count: int, subscribed_scope_ids: set[str], operations: ManagerListUpdateOperations[
            ListItemT,
            UpdateContextT,
            DisplayTextT,
            ListItemDataT,
            PlaceholderDataT,
            RoleValueT,
        ]) -> bool:
    return (
        current_count == manager_list_update_snapshot_expected_count(backing_items)
        and current_count > 0
        and not manager_list_update_snapshot_scopes_changed(backing_items, current_count, subscribed_scope_ids, operations)
        and all(
            not (row_scope := operations.item_list.item(index).data(OBJECT_STATE_PATH_ROLE))
            or row_scope == operations.scope_for_item(item)
            for index, item in enumerate(backing_items)
        )
    )


def update_manager_list(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
) -> None:
    """Run the list-widget update phases for a manager widget."""
    if _show_placeholder_if_needed(operations):
        return

    update_context = operations.prepare_update()
    operations.clear_scope_cache()

    preserve_selection_during_update(
        operations.item_list,
        operations.should_preserve_selection,
        lambda: _update_items(operations, update_context),
    )
    operations.update_button_states()


def _show_placeholder_if_needed(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
) -> bool:
    placeholder = operations.placeholder()
    if placeholder is None:
        return False

    operations.item_list.clear()
    text, data = placeholder
    placeholder_item = QListWidgetItem(text)
    placeholder_item.setData(Qt.ItemDataRole.UserRole, data)
    operations.item_list.addItem(placeholder_item)
    operations.update_button_states()
    return True


def _update_items(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
    update_context: UpdateContextT,
) -> None:
    _snapshot_backing_items: list[ListItemT] = operations.backing_items
    _snapshot_current_count: int = operations.item_list.count()
    _snapshot_subscribed_scope_ids: set[str] = operations.subscribed_scope_ids()
    if manager_list_update_snapshot_can_update_in_place(_snapshot_backing_items, _snapshot_current_count, _snapshot_subscribed_scope_ids, operations):
        _update_existing_items(operations, _snapshot_backing_items, update_context)
    else:
        _rebuild_items(operations, _snapshot_backing_items, update_context)
    operations.post_update()


def refresh_manager_list_scopes(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
    scope_ids: set[str],
    changed_paths_by_scope: dict[str, set[str]] | None = None,
) -> bool:
    """Refresh visual roles for existing rows addressed by ObjectState scope."""
    if not scope_ids:
        return False
    if operations.placeholder() is not None:
        update_manager_list(operations)
        return True

    update_context = operations.prepare_update()
    refreshed = False
    for index, item_obj in enumerate(operations.backing_items):
        scope_id = operations.scope_for_item(item_obj)
        if scope_id not in scope_ids:
            continue
        list_item = operations.item_list.item(index)
        if list_item is None:
            continue
        _refresh_list_item(
            operations,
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
        operations.update_button_states()
    return refreshed


def _update_existing_items(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
    backing_items: list[ListItemT],
    update_context: UpdateContextT,
) -> None:
    for index, item_obj in enumerate(backing_items):
        list_item = operations.item_list.item(index)
        if list_item is None:
            continue
        _refresh_list_item(operations, list_item, item_obj, index, update_context)
        scope_id = operations.scope_for_item(item_obj)
        if scope_id and scope_id not in operations.subscribed_scope_ids():
            operations.subscribe_flash(item_obj, list_item, scope_id)


def _rebuild_items(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
    backing_items: list[ListItemT],
    update_context: UpdateContextT,
) -> None:
    operations.cleanup_flash_subscriptions()
    operations.clear_scope_to_list_item()
    # Transfer surviving Qt rows instead of reconstructing their local view state.
    retained_rows = {}
    for row_index in reversed(range(operations.item_list.count())):
        row = operations.item_list.takeItem(row_index)
        scope_id = row.data(OBJECT_STATE_PATH_ROLE)
        if scope_id:
            retained_rows[scope_id] = row

    for index, item_obj in enumerate(backing_items):
        display_text = operations.format_item(item_obj, index, update_context)
        scope_id = operations.scope_for_item(item_obj)
        list_item = retained_rows.pop(scope_id, None)
        if list_item is None:
            list_item = QListWidgetItem(display_text)
        else:
            list_item.setText(display_text)
        _apply_item_roles(operations, list_item, item_obj, index, display_text)
        operations.item_list.addItem(list_item)
        operations.subscribe_flash(item_obj, list_item, scope_id)


def _refresh_list_item(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
    list_item: QListWidgetItem,
    item_obj: ListItemT,
    index: int,
    update_context: UpdateContextT,
    *,
    changed_paths: set[str] | None = None,
) -> None:
    if changed_paths and not operations.should_refresh_text_for_scope_change(
        item_obj,
        changed_paths,
    ):
        operations.refresh_styling_roles(list_item, item_obj)
        operations.apply_scope_color(list_item, item_obj, index)
        return

    display_text = operations.format_item(item_obj, index, update_context)
    text_changed = list_item.text() != display_text
    if text_changed:
        list_item.setText(display_text)
    _apply_item_roles(
        operations,
        list_item,
        item_obj,
        index,
        display_text,
        update_tooltip=text_changed,
    )


def _apply_item_roles(
    operations: ManagerListUpdateOperations[
        ListItemT,
        UpdateContextT,
        DisplayTextT,
        ListItemDataT,
        PlaceholderDataT,
        RoleValueT,
    ],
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
        operations.list_item_data_for(item_obj, index),
    )
    if update_tooltip:
        tooltip = operations.tooltip_for(item_obj)
        if list_item.toolTip() != tooltip:
            list_item.setToolTip(tooltip)
    for role_offset, value in operations.extra_data_for(item_obj, index).items():
        _set_item_data_if_changed(
            list_item,
            Qt.ItemDataRole.UserRole + role_offset,
            value,
        )
    operations.set_styling_roles(list_item, display_text, item_obj)
    operations.apply_scope_color(list_item, item_obj, index)


def _set_item_data_if_changed(
    list_item: QListWidgetItem,
    role: int,
    value: RoleValueT,
) -> None:
    if list_item.data(role) != value:
        list_item.setData(role, value)
