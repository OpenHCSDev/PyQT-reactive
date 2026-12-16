"""Nominal contracts used by configuration hierarchy tree widgets."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from pyqt_reactive.widgets.shared.scope_visual_config import ScopeColorScheme


class ScopeColorSchemeHost:
    """Widget/window that owns a scope color scheme."""

    _scope_color_scheme: ScopeColorScheme | None


class TreeFlashColorProvider(ABC):
    """Provides precomputed flash colors for ObjectState-backed delegates."""

    @abstractmethod
    def get_flash_color_for_object_state_path(self, object_state_path: str) -> Optional[QColor]:
        """Return the current flash color for a delegate-painted ObjectState row."""
        ...

    @abstractmethod
    def acknowledge_flash_paint(self, object_state_path: str, window: QWidget, alpha: int) -> None:
        """Acknowledge a genuine renderer contribution to the playback owner."""
        ...


