"""
Widget adapters that wrap Qt widgets to implement OpenHCS ABCs.

Normalizes Qt's inconsistent APIs:
- QLineEdit.text() vs QSpinBox.value() vs QComboBox.currentData()
- QLineEdit.setText() vs QSpinBox.setValue() vs QComboBox.setCurrentIndex()
- QLineEdit.setPlaceholderText() vs QSpinBox.setSpecialValueText()

All adapters implement consistent interface via ABCs:
- get_value() / set_value() for all widgets
- set_placeholder() for all widgets
- connect_change_signal() for all widgets

Mirrors MemoryTypeConverter pattern - adapters normalize inconsistent APIs.
"""

from abc import ABCMeta, _abc_init
from collections.abc import Callable
from enum import Enum
from typing import Any

from metaclass_registry import AbstractHooksMeta

try:
    from PySide6.QtCore import QLocale, QObject
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import (
        QComboBox,
        QDoubleSpinBox,
        QGroupBox,
        QKeySequenceEdit,
        QLineEdit,
        QSpinBox,
        QWidget,
    )

    from pyqt_reactive.theming.themed_checkbox import ThemedCheckBox
    PYQT6_AVAILABLE = True
    # PyQt-specific metaclass that combines ABCMeta with Qt's metaclass
    # Order matters: ABCMeta first (it's the "primary" metaclass for ABC functionality)
    _QtMetaclass = type(QObject)
    class PyQtWidgetMeta(AbstractHooksMeta, _QtMetaclass, ABCMeta):
        """A Qt class that also inherits declared hooks, ABCs or class keywords.

        Shiboken's type constructor takes only (name, bases, namespace) and does not
        chain to ABCMeta, and Shiboken builds instances without object.__new__'s
        abstract check. This metaclass hands the class keywords to
        ``__init_subclass__``, records every abstract method the MRO still resolves
        (AbstractHooksMeta, as Textual's widgets do), and refuses to build an instance
        of a class that leaves one open.
        """

        def __new__(mcs, name, bases, namespace, **kwargs):
            # The constructor is what hands class keywords to __init_subclass__, so the
            # parents' __init_subclass__ ran with none; run it with the keywords
            # (DeclaredViews' shows=, for one) once the class exists.
            cls = super().__new__(mcs, name, bases, namespace)
            # Shiboken's type constructor does not chain to ABCMeta.__new__, so
            # initialize _abc_impl here or isinstance/issubclass raise AttributeError.
            _abc_init(cls)
            if kwargs:
                super(cls, cls).__init_subclass__(**kwargs)
            return cls

        def __init__(cls, name, bases, namespace, **kwargs):
            super().__init__(name, bases, namespace)

        def __call__(cls, *args, **kwargs):
            if cls.__abstractmethods__:
                missing = ", ".join(sorted(cls.__abstractmethods__))
                raise TypeError(f"Can't instantiate {cls.__qualname__}, which leaves {missing} abstract")
            return super().__call__(*args, **kwargs)
except ImportError:
    PYQT6_AVAILABLE = False
    # Create dummy base classes for type hints
    QLineEdit = QSpinBox = QDoubleSpinBox = QComboBox = object
    ThemedCheckBox = QKeySequenceEdit = QWidget = object
    PyQtWidgetMeta = ABCMeta

from .widget_protocols import (
    ChangeSignalEmitter,
    PlaceholderCapable,
    PlaceholderStateTrackable,
    RangeConfigurable,
    ResolvedValuePreviewSettable,
    ValueGettable,
    ValueSettable,
    WidgetCapability,
    widget_supports_capability,
)

if PYQT6_AVAILABLE:

    class PlaceholderStateMixin(PlaceholderStateTrackable):
        """Nominal placeholder-state storage for Qt widget adapters."""

        widget_capabilities = frozenset({WidgetCapability.PLACEHOLDER_STATE})

        def __init__(self, *args, **kwargs):
            self._placeholder_state_active = False
            self._cached_placeholder_text: str | None = None
            self._cached_placeholder_resolved_value: Any = None
            super().__init__(*args, **kwargs)

        def has_placeholder_state(self) -> bool:
            return self._placeholder_state_active or self._cached_placeholder_text is not None

        def mark_placeholder_state(self) -> None:
            self._placeholder_state_active = True

        def clear_placeholder_state(self) -> None:
            self._placeholder_state_active = False

        def cached_placeholder_text(self) -> str | None:
            return self._cached_placeholder_text

        def set_cached_placeholder_text(self, placeholder_text: str) -> None:
            self._cached_placeholder_text = placeholder_text

        def cached_placeholder_resolved_value(self) -> Any:
            return self._cached_placeholder_resolved_value

        def set_cached_placeholder_resolved_value(self, value: Any) -> None:
            self._cached_placeholder_resolved_value = value

        def clear_placeholder_cache(self) -> None:
            self._cached_placeholder_text = None
            self._cached_placeholder_resolved_value = None


    class LineEditAdapter(PlaceholderStateMixin, QLineEdit, ValueGettable, ValueSettable, PlaceholderCapable,
                          ChangeSignalEmitter, metaclass=PyQtWidgetMeta):
        """
        Adapter for QLineEdit implementing OpenHCS ABCs.
        
        Normalizes Qt API to OpenHCS contracts:
        - .text() → .get_value()
        - .setText() → .set_value()
        - .setPlaceholderText() → .set_placeholder()
        - .textChanged → .connect_change_signal()
        """
        
        _widget_id = "line_edit"
        
        def get_value(self) -> Any:
            """Implement ValueGettable ABC."""
            text = self.text().strip()
            return None if text == "" else text
        
        def set_value(self, value: Any) -> None:
            """Implement ValueSettable ABC."""
            self.setText("" if value is None else str(value))
        
        def set_placeholder(self, text: str) -> None:
            """Implement PlaceholderCapable ABC."""
            self.setPlaceholderText(text)
        
        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            self.textChanged.connect(lambda: callback(self.get_value()))
        
        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            try:
                self.textChanged.disconnect(callback)
            except TypeError:
                # Signal not connected - ignore
                pass
    class KeySequenceEditAdapter(
        PlaceholderStateMixin,
        QKeySequenceEdit,
        ValueGettable,
        ValueSettable,
        ChangeSignalEmitter,
        metaclass=PyQtWidgetMeta,
    ):
        """Capture complete portable Qt key sequences before committing them."""

        _widget_id = "key_sequence_edit"

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._change_signal_wrappers: dict[
                Callable[[Any], None],
                Callable[[], None],
            ] = {}

        def get_value(self) -> str:
            """Return the complete key sequence in portable text form."""

            return self.keySequence().toString(
                QKeySequence.SequenceFormat.PortableText
            )

        def set_value(self, value: Any) -> None:
            """Assign a portable key sequence."""

            self.setKeySequence(QKeySequence("" if value is None else str(value)))

        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Commit only after Qt has finished capturing the sequence."""

            if callback in self._change_signal_wrappers:
                return
            def wrapper() -> None:
                callback(self.get_value())

            self._change_signal_wrappers[callback] = wrapper
            self.editingFinished.connect(wrapper)

        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Disconnect callbacks registered at this semantic boundary."""

            wrapper = self._change_signal_wrappers.pop(callback, None)
            if wrapper is None:
                return
            try:
                self.editingFinished.disconnect(wrapper)
            except TypeError:
                pass


    class SpinBoxAdapter(PlaceholderStateMixin, QSpinBox, ValueGettable, ValueSettable, PlaceholderCapable,
                         RangeConfigurable, ChangeSignalEmitter, metaclass=PyQtWidgetMeta):
        """
        Adapter for QSpinBox implementing OpenHCS ABCs.
        
        Handles None values using special value text mechanism.
        When value is None, displays placeholder text at minimum value.
        """
        
        _widget_id = "spin_box"
        
        def __init__(self, parent=None):
            super().__init__(parent)
            # Configure for None-aware behavior
            self.setSpecialValueText(" ")  # Empty special value = None
            self.setRange(-2147483648, 2147483647)  # Default int range
        
        def get_value(self) -> Any:
            """Implement ValueGettable ABC."""
            if self.value() == self.minimum() and self.specialValueText():
                return None
            return self.value()
        
        def set_value(self, value: Any) -> None:
            """Implement ValueSettable ABC."""
            if value is None:
                self.setValue(self.minimum())
            else:
                self.setValue(int(value))
        
        def set_placeholder(self, text: str) -> None:
            """Implement PlaceholderCapable ABC."""
            # For spinbox, placeholder is shown when at minimum with special value text
            self.setSpecialValueText(text)
        
        def configure_range(self, minimum: float, maximum: float) -> None:
            """Implement RangeConfigurable ABC."""
            self.setRange(int(minimum), int(maximum))
        
        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            self.valueChanged.connect(lambda: callback(self.get_value()))
        
        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            try:
                self.valueChanged.disconnect(callback)
            except TypeError:
                pass
    
    
    class DoubleSpinBoxAdapter(PlaceholderStateMixin, QDoubleSpinBox, ValueGettable, ValueSettable,
                               PlaceholderCapable, RangeConfigurable,
                               ChangeSignalEmitter, metaclass=PyQtWidgetMeta):
        """
        Adapter for QDoubleSpinBox implementing OpenHCS ABCs.
        
        Handles None values and floating-point ranges.
        """
        
        _widget_id = "double_spin_box"
        
        def __init__(self, parent=None):
            from pyqt_reactive.forms.widget_strategies import WidgetConfig
            super().__init__(parent)
            self.setSpecialValueText(" ")
            self.setRange(-1e308, 1e308)  # Default float range
            self.setDecimals(WidgetConfig.FLOAT_PRECISION)  # Use configured precision

        def textFromValue(self, value: float) -> str:  # noqa: N802 - Qt virtual method
            """Display the shortest localized decimal that preserves the value."""
            locale = self.locale()
            options = locale.numberOptions()
            if self.isGroupSeparatorShown():
                options &= ~QLocale.NumberOption.OmitGroupSeparator
            else:
                options |= QLocale.NumberOption.OmitGroupSeparator
            locale.setNumberOptions(options)
            return locale.toString(
                value, "f", QLocale.FloatingPointPrecisionOption.FloatingPointShortest
            )
        
        def get_value(self) -> Any:
            """Implement ValueGettable ABC."""
            if self.value() == self.minimum() and self.specialValueText():
                return None
            return self.value()
        
        def set_value(self, value: Any) -> None:
            """Implement ValueSettable ABC."""
            if value is None:
                self.setValue(self.minimum())
            else:
                self.setValue(float(value))
        
        def set_placeholder(self, text: str) -> None:
            """Implement PlaceholderCapable ABC."""
            self.setSpecialValueText(text)
        
        def configure_range(self, minimum: float, maximum: float) -> None:
            """Implement RangeConfigurable ABC."""
            self.setRange(minimum, maximum)
        
        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            self.valueChanged.connect(lambda: callback(self.get_value()))
        
        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            try:
                self.valueChanged.disconnect(callback)
            except TypeError:
                pass
    
    
    class ComboBoxAdapter(PlaceholderStateMixin, QComboBox, ValueGettable, ValueSettable, PlaceholderCapable,
                         ChangeSignalEmitter, metaclass=PyQtWidgetMeta):
        """
        Adapter for QComboBox implementing OpenHCS ABCs.
        
        Stores actual values in itemData, not just display text.
        Supports enum population and selection.
        """
        
        _widget_id = "combo_box"
        
        def get_value(self) -> Any:
            """Implement ValueGettable ABC."""
            if self.currentIndex() < 0:
                return None
            return self.itemData(self.currentIndex())
        
        def set_value(self, value: Any) -> None:
            """Implement ValueSettable ABC."""
            # Find index of item with matching data
            for i in range(self.count()):
                if self.itemData(i) == value:
                    self.setCurrentIndex(i)
                    return
            # Value not found - clear selection
            self.setCurrentIndex(-1)
        
        def set_placeholder(self, text: str) -> None:
            """Implement PlaceholderCapable ABC."""
            # ComboBox placeholder is shown when no selection
            self.setPlaceholderText(text)
        
        def populate_enum(self, enum_type: type) -> None:
            """
            Populate combobox with enum values.
            
            Args:
                enum_type: The Enum class to populate from
            """
            if not isinstance(enum_type, type) or not issubclass(enum_type, Enum):
                raise TypeError(f"{enum_type} is not an Enum type")
            
            self.clear()
            for enum_value in enum_type:
                self.addItem(enum_value.name, enum_value)
        
        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            self.currentIndexChanged.connect(lambda: callback(self.get_value()))
        
        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            try:
                self.currentIndexChanged.disconnect(callback)
            except TypeError:
                pass
    
    
    class CheckBoxAdapter(PlaceholderStateMixin, ThemedCheckBox, ValueGettable, ValueSettable,
                         ChangeSignalEmitter, metaclass=PyQtWidgetMeta):
        """
        Adapter for QCheckBox implementing OpenHCS ABCs.

        Returns bool values, treats None as False.
        """

        _widget_id = "check_box"

        def get_value(self) -> Any:
            """Implement ValueGettable ABC."""
            return self.isChecked()

        def set_value(self, value: Any) -> None:
            """Implement ValueSettable ABC."""
            self.setChecked(bool(value) if value is not None else False)

        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            self.stateChanged.connect(lambda: callback(self.get_value()))

        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            try:
                self.stateChanged.disconnect(callback)
            except TypeError:
                pass


    class CheckboxGroupAdapter(PlaceholderStateMixin, QGroupBox, ValueGettable, ValueSettable,
                               ResolvedValuePreviewSettable, ChangeSignalEmitter,
                               metaclass=PyQtWidgetMeta):
        """
        Adapter for checkbox group (List[Enum]) implementing OpenHCS ABCs.

        Manages a group of NoneAwareCheckBox widgets for multi-selection.
        Returns List[Enum] or None (for placeholder state).

        This eliminates duck typing - instead of checking for _checkboxes attribute,
        we use proper ABC inheritance.
        """

        _widget_id = "checkbox_group"

        def __init__(self, parent=None):
            super().__init__(parent)
            # Dictionary mapping enum values to checkbox widgets
            self._checkboxes = {}

        def checkbox_items(self) -> tuple[tuple[Any, Any], ...]:
            """Return enum-to-checkbox items for group-level placeholder logic."""
            return tuple(self._checkboxes.items())

        def checkbox_widgets(self) -> tuple[Any, ...]:
            """Return checkboxes managed by this group."""
            return tuple(self._checkboxes.values())

        def get_value(self) -> Any:
            """
            Implement ValueGettable ABC.

            Returns:
                - None if all checkboxes are in placeholder state (inherit from parent)
                - List[Enum] of checked items if any checkbox has been clicked
            """
            # Check if any checkbox has a concrete value (not placeholder)
            has_concrete_value = any(
                checkbox.get_value() is not None
                for checkbox in self._checkboxes.values()
            )

            if not has_concrete_value:
                # All checkboxes are in placeholder state - return None to inherit from parent
                return None

            # All checkboxes are concrete (signal handler converted them)
            # Return list of enum values where checkbox is checked
            return [
                enum_val for enum_val, checkbox in self._checkboxes.items()
                if checkbox.get_value() == True
            ]

        def set_value(self, value: Any) -> None:
            """
            Implement ValueSettable ABC.

            Args:
                value: None (placeholder state) or List[Enum] (concrete values)
            """
            if value is None:
                # None means inherit from parent - initialize all checkboxes in placeholder state
                for checkbox in self._checkboxes.values():
                    checkbox.set_value(None)
            elif isinstance(value, list):
                # Explicit list - set concrete values
                for enum_value, checkbox in self._checkboxes.items():
                    # Set to True if in list, False if not (both are concrete values)
                    checkbox.set_value(enum_value in value)
            else:
                raise TypeError(
                    "CheckboxGroupAdapter values must be list or None, "
                    f"got {type(value).__name__}."
                )

        def set_resolved_value_preview(self, value: Any) -> None:
            """Preview a resolved enum list while preserving raw placeholder state."""
            if value is None:
                inherited_values = frozenset()
            elif isinstance(value, list):
                inherited_values = frozenset(value)
            else:
                raise TypeError(
                    "CheckboxGroupAdapter resolved previews must be list or None, "
                    f"got {type(value).__name__}."
                )

            for enum_value, checkbox in self.checkbox_items():
                if not isinstance(checkbox, ResolvedValuePreviewSettable):
                    raise TypeError(
                        "Checkbox group children must implement "
                        "ResolvedValuePreviewSettable."
                    )
                checkbox.set_resolved_value_preview(enum_value in inherited_values)
            self.mark_placeholder_state()

        def connect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """
            Implement ChangeSignalEmitter ABC.

            Connects to all checkboxes in the group.
            """
            for checkbox in self._checkboxes.values():
                checkbox.stateChanged.connect(
                    self._make_checkbox_group_handler(callback)
                )

        def _make_checkbox_group_handler(self, callback: Callable[[Any], None]) -> Callable[[Any], None]:
            """Return a handler that promotes the whole enum list to concrete."""
            def handler(_state: Any) -> None:
                for checkbox in self.checkbox_widgets():
                    checkbox.convert_placeholder_to_concrete()
                self.clear_placeholder_state()
                callback(self.get_value())

            return handler

        def has_placeholder_state(self) -> bool:
            return super().has_placeholder_state() or any(
                widget_supports_capability(checkbox, WidgetCapability.PLACEHOLDER_STATE)
                and isinstance(checkbox, PlaceholderStateTrackable)
                and checkbox.has_placeholder_state()
                for checkbox in self.checkbox_widgets()
            )

        def disconnect_change_signal(self, callback: Callable[[Any], None]) -> None:
            """Implement ChangeSignalEmitter ABC."""
            for checkbox in self._checkboxes.values():
                try:
                    checkbox.stateChanged.disconnect(callback)
                except TypeError:
                    pass


# Manual registration of adapters in WIDGET_IMPLEMENTATIONS
# (PyQtWidgetMeta doesn't auto-register like WidgetMeta does)
if PYQT6_AVAILABLE:
    from .widget_protocols import (
        ChangeSignalEmitter,
        PlaceholderCapable,
        PlaceholderStateTrackable,
        RangeConfigurable,
        ResolvedValuePreviewSettable,
        ValueGettable,
        ValueSettable,
    )

    # Register all adapter classes
    adapters = [
        LineEditAdapter,
        SpinBoxAdapter,
        DoubleSpinBoxAdapter,
        ComboBoxAdapter,
        CheckBoxAdapter,
        CheckboxGroupAdapter,
    ]

    for adapter_class in adapters:
        widget_id = adapter_class._widget_id

        # Track capabilities
        capabilities = set()
        abc_types = {
            ValueGettable, ValueSettable, PlaceholderCapable,
            PlaceholderStateTrackable, RangeConfigurable, ChangeSignalEmitter,
            ResolvedValuePreviewSettable,
        }

        for abc_type in abc_types:
            if issubclass(adapter_class, abc_type):
                capabilities.add(abc_type)
