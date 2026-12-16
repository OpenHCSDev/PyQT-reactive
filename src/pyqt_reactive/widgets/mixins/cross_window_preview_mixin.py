"""Mixin for widgets that consume cross-window ParameterFormManager updates.

SIMPLIFIED ARCHITECTURE:
- Listen for any change via ObjectStateRegistry.connect_listener()
- Debounce + full refresh (no complex field path matching)
- Use ObjectStateRegistry.get_ancestor_objects() to get fresh values
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Any, Callable, Dict, Optional
import logging

logger = logging.getLogger(__name__)


class CrossWindowPreviewMixin:
    """Helpers for widgets that respond to cross-window preview updates.

    SIMPLIFIED: Any change triggers a debounced full refresh.
    No complex field path matching - just refresh everything.

    Usage:
        class MyWidget(QWidget, CrossWindowPreviewMixin):
            def __init__(self):
                super().__init__()
                self._init_cross_window_preview_mixin()

                # Configure which fields to show in previews
                self.enable_preview_for_field('napari_streaming_config',
                                             format_streaming_indicator)

                # Implement _handle_full_preview_refresh()...
    """

    # Debounce delay for preview updates (ms)
    PREVIEW_UPDATE_DEBOUNCE_MS = 20

    def _init_cross_window_preview_mixin(self) -> None:
        self._preview_update_timer = None  # QTimer for debouncing

        # Per-widget preview field configuration: field_path -> formatter function
        self._preview_fields: Dict[str, Callable] = {}
        self._preview_field_fallbacks: Dict[str, Callable] = {}

        # Connect to ObjectStateRegistry for change notifications
        from objectstate import ObjectStateRegistry
        ObjectStateRegistry.connect_listener(self._on_live_context_changed)

        # CRITICAL: Disconnect when widget is destroyed to avoid accessing deleted C++ objects
        # This is a mixin, so 'self' should be a QWidget with a destroyed signal
        if hasattr(self, 'destroyed'):
            self.destroyed.connect(self._cleanup_cross_window_preview_mixin)

    def _cleanup_cross_window_preview_mixin(self) -> None:
        """Disconnect from ObjectStateRegistry when widget is destroyed."""
        from objectstate import ObjectStateRegistry
        ObjectStateRegistry.disconnect_listener(self._on_live_context_changed)
        logger.debug(f"{type(self).__name__}: disconnected from ObjectStateRegistry")

    def _on_live_context_changed(self) -> None:
        """Called when any live context value changes. Schedules debounced refresh."""
        logger.info(f"🔔 {type(self).__name__}._on_live_context_changed: scheduling preview update")
        self._schedule_preview_update()

    def _apply_preview_field_fallback(
        self, field_path: str, context: Optional[Dict[str, Any]] = None
    ) -> Any:
        """Apply fallback resolver for a preview field if registered."""
        fallback = self._preview_field_fallbacks.get(field_path)
        if fallback and context:
            return fallback(self, context)
        return None

    # --- Debounced refresh ---
    def _schedule_preview_update(self) -> None:
        """Schedule a debounced full preview refresh."""
        from PySide6.QtCore import QTimer

        logger.info(f"⏰ {type(self).__name__}._schedule_preview_update: starting {self.PREVIEW_UPDATE_DEBOUNCE_MS}ms timer")

        # Cancel existing timer (trailing debounce - restart on each change)
        if self._preview_update_timer is not None:
            self._preview_update_timer.stop()

        # Schedule new update after configured delay
        self._preview_update_timer = QTimer()
        self._preview_update_timer.setSingleShot(True)
        self._preview_update_timer.timeout.connect(self._handle_full_preview_refresh)
        self._preview_update_timer.start(max(0, self.PREVIEW_UPDATE_DEBOUNCE_MS))


    @abstractmethod
    def _handle_full_preview_refresh(self) -> None:
        """Subclasses must implement this to refresh all previews."""
        raise NotImplementedError
