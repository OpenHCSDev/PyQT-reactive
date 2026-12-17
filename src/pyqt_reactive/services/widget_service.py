"""
Consolidated Widget Service.

Merges:
- WidgetFinderService: Finding widgets in ParameterFormManager
- WidgetStylingService: Read-only styling, dimming, visual state management
- WidgetUpdateService: Low-level widget value update operations

Key features:
1. Centralized widget finding, styling, and update logic
2. Type-safe widget retrieval with fail-loud behavior
3. Signal blocking during value updates
4. Read-only styling that maintains normal appearance
"""

from functools import singledispatch
from typing import Any, Optional, Type, Callable, Dict
from PySide6.QtWidgets import (
    QWidget, QCheckBox, QLineEdit, QSpinBox, QDoubleSpinBox, 
    QComboBox, QTextEdit, QAbstractSpinBox
)
from PySide6.QtCore import Qt
from pyqt_reactive.protocols import ValueGettable
import logging

logger = logging.getLogger(__name__)


@singledispatch
def _apply_readonly(widget: QWidget, color_scheme) -> None:
    logger.warning(f"No read-only styling for {type(widget).__name__}")


@_apply_readonly.register(QLineEdit)
@_apply_readonly.register(QTextEdit)
def _apply_readonly_text(widget: QLineEdit | QTextEdit, color_scheme) -> None:
    widget.setReadOnly(True)
    widget.setStyleSheet(f"color: {color_scheme.to_hex(color_scheme.text_primary)};")


@_apply_readonly.register(QSpinBox)
@_apply_readonly.register(QDoubleSpinBox)
def _apply_readonly_spinbox(widget: QSpinBox | QDoubleSpinBox, color_scheme) -> None:
    widget.setReadOnly(True)
    widget.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    widget.setStyleSheet(f"color: {color_scheme.to_hex(color_scheme.text_primary)};")


@_apply_readonly.register(QComboBox)
def _apply_readonly_combobox(widget: QComboBox, color_scheme) -> None:
    widget.setEnabled(False)
    widget.setStyleSheet(f"""
        QComboBox:disabled {{
            color: {color_scheme.to_hex(color_scheme.text_primary)};
            background-color: {color_scheme.to_hex(color_scheme.input_bg)};
        }}
    """)


@_apply_readonly.register(QCheckBox)
def _apply_readonly_checkbox(widget: QCheckBox, color_scheme) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)


class WidgetService:
    """
    Consolidated service for widget finding, styling, and value updates.
    """

    def __init__(self):
        """Initialize widget service with dependencies."""
        from pyqt_reactive.forms.widget_operations import WidgetOperations
        from pyqt_reactive.forms.widget_strategies import PySide6WidgetEnhancer

        self.widget_ops = WidgetOperations
        self.widget_enhancer = PySide6WidgetEnhancer

    # ========== WIDGET FINDING (from WidgetFinderService) ==========

    @staticmethod
    def find_optional_checkbox(manager, param_name: str) -> Optional[QCheckBox]:
        """Find optional checkbox for a parameter."""
        if param_name not in manager.widgets:
            logger.debug(f"No widget for param_name={param_name}")
            return None
        
        container = manager.widgets[param_name]
        ids = manager.service.generate_field_ids_direct(manager.config.field_id, param_name)
        checkbox = container.findChild(QCheckBox, ids['optional_checkbox_id'])
        
        if checkbox:
            logger.debug(f"Found optional checkbox for param_name={param_name}")
        return checkbox

    @staticmethod
    def find_nested_checkbox(manager, param_name: str) -> Optional[QCheckBox]:
        """Find checkbox in nested manager's container."""
        if param_name not in manager.widgets:
            return None
        
        container = manager.widgets[param_name]
        ids = manager.service.generate_field_ids_direct(manager.config.field_id, param_name)
        return container.findChild(QCheckBox, ids['optional_checkbox_id'])

    @staticmethod
    def find_group_box(container: QWidget, group_box_type: Type = None) -> Optional[QWidget]:
        """Find group box within container."""
        if group_box_type is None:
            from pyqt_reactive.widgets.shared.clickable_help_components import (
                GroupBoxWithHelp,
            )

            group_box_type = GroupBoxWithHelp
        
        return container.findChild(group_box_type)

    # ========== PARAMETER DISPLAY INFO ==========

    @staticmethod
    def get_parameter_display_info(param_name: str, param_type: Type,
            manager=None, description: Optional[str] = None) -> Dict[str, Any]:
        """
        Get parameter display information including description from ObjectState._parameter_descriptions.
        
        Args:
            param_name: Name of the parameter
            param_type: Type of the parameter
            manager: Optional ParameterFormManager instance for context
            description: Optional parameter description to use
        
        Returns:
            Dictionary with display information (field_label, description, etc.)
        """
        # Get manager from context if not provided
        if manager is None:
            return {}
        
        resolved_description = description
        param_info = manager.form_structure.get_parameter_info(param_name)
        if resolved_description is None and param_info is not None:
            resolved_description = param_info.description

        if resolved_description is None:
            dotted = manager._object_state_path_for_field(param_name).value
            raw = manager.state.parameter_descriptions.get(dotted)
            if raw is not None:
                resolved_description = raw if isinstance(raw, str) else raw.description

        display_info = manager.service.get_parameter_display_info(
            param_name,
            param_type,
            description=resolved_description,
        )
        logger.debug(
            "get_parameter_display_info: param_name=%s, description=%s",
            param_name,
            display_info.get("description"),
        )
        return display_info

    # ========== WIDGET STYLING (from WidgetStylingService) ==========

    @staticmethod
    def make_readonly(widget: QWidget, color_scheme) -> None:
        """Make a widget read-only without greying it out."""
        _apply_readonly(widget, color_scheme)

    # ========== WIDGET VALUE UPDATES (from WidgetUpdateService) ==========

    def update_widget_value(
        self,
        widget: QWidget,
        value: Any,
        param_name: str | None = None,
        skip_context_behavior: bool = False,
        manager=None
    ) -> None:
        """Update widget value with signal blocking and optional placeholder application."""
        if self._widget_value_needs_update(widget, value):
            self._execute_with_signal_blocking(widget, lambda: self._dispatch_widget_update(widget, value))

        if not skip_context_behavior and manager:
            self._apply_context_behavior(widget, value, param_name, manager)

    def overwrite_widget_value(
        self,
        widget: QWidget,
        value: Any,
        param_name: str | None = None,
        skip_context_behavior: bool = False,
        manager=None,
    ) -> None:
        """Authoritatively replace a widget value without reading editor state.

        Reset and restore operations discard any transient text in the editor,
        including syntactically incomplete text that cannot be extracted
        through ``ValueGettable``. Ordinary reactive refreshes should continue
        to use :meth:`update_widget_value` so equal assignments are skipped.
        """
        self._execute_with_signal_blocking(
            widget,
            lambda: self._dispatch_widget_update(widget, value),
        )

        if not skip_context_behavior and manager:
            self._apply_context_behavior(widget, value, param_name, manager)

    @staticmethod
    def _widget_value_needs_update(widget: QWidget, value: Any) -> bool:
        """Return whether a widget assignment would change its nominal value."""
        if not isinstance(widget, ValueGettable):
            return True
        return widget.get_value() != value

    def _execute_with_signal_blocking(self, widget: QWidget, operation: Callable) -> None:
        """Execute operation with widget signals blocked."""
        widget.blockSignals(True)
        operation()
        widget.blockSignals(False)

    def _dispatch_widget_update(self, widget: QWidget, value: Any) -> None:
        """Dispatch widget update using ABC-based operations."""
        self.widget_ops.set_value(widget, value)

    def _apply_context_behavior(
        self,
        widget: QWidget,
        value: Any,
        param_name: str,
        manager
    ) -> None:
        """Apply placeholder behavior based on value."""
        logger.debug(
            "Applying context behavior for %s.%s, value=%r",
            manager.field_id,
            param_name,
            value,
        )

        if not param_name or not manager.object_instance:
            logger.debug("Skipping context behavior without param_name or object_instance")
            return

        if value is None:
            self.show_resolved_value_as_placeholder(widget, param_name, manager)
        elif value is not None:
            if self.widget_enhancer.has_placeholder_state(widget):
                logger.debug("Clearing placeholder state for concrete value")
                self.widget_enhancer._clear_placeholder_state(widget)

    def show_resolved_value_as_placeholder(self, widget: QWidget, param_name: str, manager) -> bool:
        """Preview an unset field: show the value it resolves to; return whether one was shown.

        The preview is the state's resolved read of the field. The field's own
        value stays unset, and the source of the shown value is the same state's
        ``get_provenance`` answer for the same path.
        """
        full_path = manager._object_state_path_for_field(param_name).value
        resolved_value = manager.state.get_resolved_value(full_path)
        placeholder_text = manager.config.placeholder_wording.text(
            manager.state, full_path, resolved_value
        )
        if not placeholder_text:
            return False
        self.widget_enhancer.apply_placeholder_with_value(widget, resolved_value, placeholder_text)
        return True

