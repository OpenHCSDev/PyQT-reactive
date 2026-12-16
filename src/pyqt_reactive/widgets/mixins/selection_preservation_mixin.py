"""
Selection Preservation Utilities for PySide6 List Widgets

Simple utility functions for preserving selection when updating QListWidget contents,
similar to the ButtonListWidget pattern used in the Textual TUI.
"""

import logging
from typing import Callable
from PySide6.QtWidgets import QListWidget
from PySide6.QtCore import QSignalBlocker, Qt

logger = logging.getLogger(__name__)


def preserve_selection_during_update(
    list_widget: QListWidget,
    should_preserve_func: Callable[[], bool],
    update_func: Callable[[], None]
) -> None:
    """
    Execute a list update function while preserving selection.

    Args:
        list_widget: The QListWidget to update
        should_preserve_func: Function that returns True if selection should be preserved
        update_func: Function that updates the list widget contents
    """
    if not should_preserve_func():
        # No preservation needed, just update
        update_func()
        return

    # Save current selection
    current_item = list_widget.currentItem()
    current_id = None
    if current_item:
        item_data = current_item.data(Qt.ItemDataRole.UserRole)
        if item_data is not None:
            current_id = str(item_data)

    # Execute the update
    update_func()

    # Restore selection
    if current_id:
        restore_selection_by_id(list_widget, current_id)


def restore_selection_by_id(
    list_widget: QListWidget,
    item_id: str,
) -> None:
    """
    Restore selection to an item by its identifier.

    Args:
        list_widget: The QListWidget to update
        item_id: Identifier of the item to select
    """
    current_item = list_widget.currentItem()
    if current_item is not None:
        current_data = current_item.data(Qt.ItemDataRole.UserRole)
        if current_data is not None and str(current_data) == item_id:
            return

    for index in range(list_widget.count()):
        item = list_widget.item(index)
        item_data = item.data(Qt.ItemDataRole.UserRole)
        if item_data is not None and str(item_data) == item_id:
            signal_blocker = QSignalBlocker(list_widget)
            try:
                list_widget.setCurrentRow(index)
            finally:
                del signal_blocker
            logger.debug(f"Restored selection to: {item_id}")
            break
