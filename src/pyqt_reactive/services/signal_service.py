"""Consolidated signal blocking, destroy wiring, and cross-window registration."""

from contextlib import contextmanager
from functools import partial
import logging
from typing import Any
from weakref import ReferenceType, ref

from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)


@contextmanager
def block_signals(*widgets: QWidget):
    """Context manager for blocking widget signals."""
    for widget in widgets:
        if widget is not None:
            widget.blockSignals(True)
            logger.debug("Blocked signals on %s", type(widget).__name__)
    try:
        yield
    finally:
        for widget in widgets:
            if widget is not None:
                widget.blockSignals(False)
                logger.debug("Unblocked signals on %s", type(widget).__name__)


def _dispose_destroyed_manager(manager_reference: ReferenceType) -> None:
    """Dispose Python-owned subscriptions after Qt destroys their widget."""
    manager = manager_reference()
    if manager is not None:
        manager.dispose()


def connect_all_signals(manager: Any) -> None:
    """Wire destroy cleanup for a ParameterFormManager."""
    manager.destroyed.connect(partial(_dispose_destroyed_manager, ref(manager)))


def register_cross_window_signals(manager: Any) -> None:
    """Register a root manager's initial snapshot for cross-window change tracking."""
    if manager._parent_manager is not None:
        return

    manager._initial_values_on_open = {
        k: v for k, v in manager.state.parameters.items() if v is not None
    }
    from objectstate import ObjectStateRegistry

    logger.debug("🔍 REGISTER: %s (total: %d)", manager.field_id, len(ObjectStateRegistry.get_all()))
