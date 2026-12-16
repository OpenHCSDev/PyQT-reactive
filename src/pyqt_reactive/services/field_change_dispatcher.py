"""
Unified Field Change Dispatcher.

Centralizes all field change handling into a single event-driven dispatcher.
Replaces callback spaghetti with a clean architecture.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from objectstate import DottedFieldPath
from formbridge.flash_trace import flash_trace


if TYPE_CHECKING:
    from pyqt_reactive.forms.parameter_form_manager import ParameterFormManager

logger = logging.getLogger(__name__)

# Debug flag for verbose dispatcher logging
DEBUG_DISPATCHER = False


@dataclass
class FieldChangeEvent:
    """Immutable event representing a field change."""

    field_name: str  # Leaf field name
    value: Any  # New value
    source_manager: "ParameterFormManager"  # Where change originated
    is_reset: bool = False  # True if this is a reset operation (don't track as user-set)


@dataclass(frozen=True)
class FieldDispatchContext:
    """Resolved dispatch facts shared by field-change stages."""

    event: FieldChangeEvent
    source: "ParameterFormManager"
    root: "ParameterFormManager"
    field_path: DottedFieldPath

    @classmethod
    def from_event(cls, event: FieldChangeEvent) -> "FieldDispatchContext":
        source = event.source_manager
        return cls(
            event=event,
            source=source,
            root=source.form_tree.root(),
            field_path=source._object_state_path_for_field(event.field_name),
        )


def _update_source_state(context: FieldDispatchContext) -> set[str]:
    """Apply the edited value to ObjectState and sync the source widget."""
    from objectstate import ObjectStateRegistry

    if context.source.before_mutation is not None:
        context.source.before_mutation()
    if context.event.is_reset:
        changed_paths = context.source.state.update_parameter(
            context.field_path.value,
            context.event.value,
        )
    else:
        with ObjectStateRegistry.defer_live_invalidations():
            changed_paths = context.source.state.update_parameter(
                context.field_path.value,
                context.event.value,
            )
    context.source.sync_after_model_field_change(
        context.event.field_name,
        changed_paths=changed_paths,
    )
    if DEBUG_DISPATCHER:
        reset_note = " (reset to None)" if context.event.is_reset else ""
        logger.info("  ✅ Updated state.parameters[%s]%s", context.field_path.value, reset_note)
    return changed_paths


def _refresh_sibling_placeholders(context: FieldDispatchContext) -> None:
    """Refresh inherited placeholders in sibling forms under the same parent."""
    parent = context.source._parent_manager
    if parent is None:
        if DEBUG_DISPATCHER:
            logger.info("  ℹ️  No parent manager (root-level field)")
        return

    field_name = context.event.field_name
    if DEBUG_DISPATCHER:
        logger.info("  🔍 Looking for siblings with field %r in %s", field_name, parent.field_id)
        logger.info("  🔍 Parent has %d nested managers: %s", len(parent.nested_managers), list(parent.nested_managers.keys()))

    siblings_refreshed = 0
    for name, sibling in parent.nested_managers.items():
        if sibling is context.source:
            if DEBUG_DISPATCHER:
                logger.debug("    ⏭️  Skipping %s (is source)", name)
            continue
        has_field = field_name in sibling.widgets
        if DEBUG_DISPATCHER:
            sibling_type = "None" if sibling.object_instance is None else type(sibling.object_instance).__name__
            logger.info("    🔍 Sibling %s: type=%s, has_field=%s", name, sibling_type, has_field)
        if not has_field:
            continue
        _refresh_single_sibling_field(sibling, field_name)
        siblings_refreshed += 1

    if DEBUG_DISPATCHER:
        logger.info("  ✅ Refreshed %d sibling(s)", siblings_refreshed)


def _refresh_single_sibling_field(manager: "ParameterFormManager", field_name: str) -> None:
    if DEBUG_DISPATCHER:
        logger.info("      🔄 _refresh_single_field: %s.%s", manager.field_id, field_name)
    if field_name not in manager.widgets:
        if DEBUG_DISPATCHER:
            logger.warning("      ⏭️  Field %s not in widgets, skipping", field_name)
        return
    current_value = manager.parameters.get(field_name)
    if current_value is not None:
        if DEBUG_DISPATCHER:
            logger.info("      ⏭️  Field %s has concrete value (%s), skipping placeholder refresh", field_name, type(current_value).__name__)
        return
    if DEBUG_DISPATCHER:
        logger.info("      ✅ Refreshing placeholder for %s.%s", manager.field_id, field_name)
    manager._parameter_ops_service.refresh_single_placeholder(manager, field_name)


def _emit_root_signals(context: FieldDispatchContext) -> None:
    """Emit root-manager signals consumed by editor and cross-window listeners."""
    logger.debug("🔔 DISPATCHER: Emitting parameter_changed from root")
    logger.debug("  source.field_id=%s", context.source.field_id)
    logger.debug("  root.field_id=%s", context.root.field_id)
    logger.debug("  event.field_name=%s", context.event.field_name)
    logger.debug("  field_path=%s", context.field_path.value)
    logger.debug("  value type=%s", type(context.event.value).__name__)

    context.root.parameter_changed.emit(context.field_path.value, context.event.value)
    logger.debug("  ✅ Emitted parameter_changed(%s, ...) from root", context.field_path.value)

    root_manager = context.root
    full_path = context.field_path.value
    if root_manager.state.should_skip_updates():
        logger.warning("  🚫 Cross-window BLOCKED: _should_skip_updates()=True for %s", root_manager.field_id)
        return
    logger.debug("  📡 Emitting context_changed: scope=%s, path=%s", root_manager.scope_id, full_path)
    root_manager.context_changed.emit(root_manager.scope_id or "", full_path)
    logger.debug("  ✅ context_changed emitted")


class FieldChangeDispatcher:
    """Singleton coordinator for all field changes."""

    _instance = None
    _LIVE_CONTEXT_DEBOUNCE_MS = 0

    def __init__(self) -> None:
        self._live_context_timer = None

    @classmethod
    def instance(cls) -> "FieldChangeDispatcher":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def dispatch(self, event: FieldChangeEvent) -> None:
        """Handle a field change event."""
        source = event.source_manager
        if DEBUG_DISPATCHER:
            reset_tag = " [RESET]" if event.is_reset else ""
            logger.info("🚀 DISPATCH%s: %s.%s = %s", reset_tag, source.field_id, event.field_name, repr(event.value)[:50])

        if source._dispatching:
            if DEBUG_DISPATCHER:
                logger.warning("🚫 DISPATCH BLOCKED: %s already dispatching (reentrancy guard)", source.field_id)
            return
        source._dispatching = True

        try:
            if source._in_reset and not event.is_reset:
                if DEBUG_DISPATCHER:
                    logger.warning("🚫 DISPATCH BLOCKED: %s has _in_reset=True", source.field_id)
                return

            logger.debug(
                "🔬 RESET_TRACE: DISPATCHER: is_reset=%s, field=%s, value=%s",
                event.is_reset,
                event.field_name,
                repr(event.value)[:50],
            )

            context = FieldDispatchContext.from_event(event)
            flash_trace(
                "dispatch.context",
                source=context.source.field_id,
                root=context.root.field_id,
                field_path=context.field_path.value,
                reset=context.event.is_reset,
            )
            _update_source_state(context)
            _refresh_sibling_placeholders(context)
            self._notify_live_context(context)
            if context.event.field_name == "enabled":
                context.source.sync_enabled_field_visuals(context.event.value)
                if DEBUG_DISPATCHER:
                    logger.info("  ✅ Applied enabled styling")
            _emit_root_signals(context)

        except Exception:
            self._flush_pending_invalidations_after_failure()
            raise
        finally:
            source._dispatching = False

    def _notify_live_context(self, context: FieldDispatchContext) -> None:
        if context.event.is_reset or not self._schedule_debounced_flush():
            self._flush_live_context()

    def _schedule_debounced_flush(self) -> bool:
        try:
            from PySide6.QtCore import QCoreApplication, QTimer
        except Exception:
            return False
        if QCoreApplication.instance() is None:
            return False
        if self._live_context_timer is None:
            self._live_context_timer = QTimer()
            self._live_context_timer.setSingleShot(True)
            self._live_context_timer.timeout.connect(self._flush_live_context)
        self._live_context_timer.start(self._LIVE_CONTEXT_DEBOUNCE_MS)
        return True

    def _flush_live_context(self) -> None:
        from objectstate import ObjectStateRegistry

        ObjectStateRegistry.flush_deferred_invalidations()
        ObjectStateRegistry._notify_change()
        if DEBUG_DISPATCHER:
            logger.info("  📣 Notified %d listeners", len(ObjectStateRegistry._change_callbacks))

    def _flush_pending_invalidations_after_failure(self) -> None:
        """Do not let a failed dispatch leak deferred cache invalidations."""
        try:
            from objectstate import ObjectStateRegistry

            if not ObjectStateRegistry.has_deferred_invalidations():
                return
            ObjectStateRegistry.flush_deferred_invalidations()
            ObjectStateRegistry._notify_change()
        except Exception:
            logger.exception("Failed to flush deferred invalidations after dispatch failure")
