"""Centralized widget operations using fail-loud ABC dispatch."""

from typing import Any, Callable, TypeVar

from pyqt_reactive.protocols import (
    ChangeSignalEmitter,
    PlaceholderCapable,
    ValueGettable,
    ValueSettable,
)
from abc import ABCMeta
from typing import Dict, Type, Set
import logging


logger = logging.getLogger(__name__)

# Global registry of widget implementations
# Maps widget_id -> widget class
WIDGET_IMPLEMENTATIONS: Dict[str, Type] = {}

# Track which ABCs each widget implements
# Maps widget class -> set of ABC classes
WIDGET_CAPABILITIES: Dict[Type, Set[Type]] = {}


class WidgetMeta(ABCMeta):
    """
    Metaclass for automatic widget registration.
    
    Mirrors StorageBackendMeta pattern:
    1. Only registers concrete implementations (no abstract methods)
    2. Requires _widget_id attribute for identification
    3. Auto-populates WIDGET_IMPLEMENTATIONS registry
    4. Tracks capabilities (which ABCs implemented)
    
    Example:
        class LineEditAdapter(QLineEdit, ValueGettable, ValueSettable, 
                              metaclass=WidgetMeta):
            _widget_id = "line_edit"
            
            def get_value(self) -> Any:
                return self.text()
            
            def set_value(self, value: Any) -> None:
                self.setText(str(value) if value is not None else "")
    
    The widget auto-registers in WIDGET_IMPLEMENTATIONS["line_edit"] when
    the class is defined.
    """
    
    def __new__(cls, name, bases, attrs):
        new_class = super().__new__(cls, name, bases, attrs)
        
        # Only register concrete implementations (no abstract methods remaining)
        if not new_class.__abstractmethods__:
            # Only concrete classes that declare their widget id participate in registration.
            widget_id = attrs.get("_widget_id")
            
            if widget_id is None:
                # No _widget_id - skip registration (might be intermediate base class)
                logger.debug(f"Skipping registration for {name} - no _widget_id attribute")
                return new_class
            
            # A widget id names one widget class. The same class statement
            # run again (a reload) takes its id back.
            existing = WIDGET_IMPLEMENTATIONS.get(widget_id)
            if existing is not None and (
                existing.__module__ != new_class.__module__
                or existing.__qualname__ != new_class.__qualname__
            ):
                raise ValueError(
                    f"Widget ID '{widget_id}' is already registered to "
                    f"{existing.__module__}.{existing.__qualname__}; "
                    f"{new_class.__module__}.{new_class.__qualname__} cannot use it too."
                )
            
            # Auto-register in global registry
            WIDGET_IMPLEMENTATIONS[widget_id] = new_class
            
            # Track capabilities (which ABCs this widget implements)
            capabilities = set()
            
            # Import ABCs to check against
            from pyqt_reactive.protocols import (
                ValueGettable, ValueSettable, PlaceholderCapable,
                RangeConfigurable, EnumSelectable, ChangeSignalEmitter
            )
            
            abc_types = {
                ValueGettable, ValueSettable, PlaceholderCapable,
                RangeConfigurable, EnumSelectable, ChangeSignalEmitter
            }
            
            # Check which ABCs this widget implements
            for abc_type in abc_types:
                if issubclass(new_class, abc_type):
                    capabilities.add(abc_type)
            
            WIDGET_CAPABILITIES[new_class] = capabilities
            
            logger.debug(
                f"Auto-registered {name} as '{widget_id}' with capabilities: "
                f"{[c.__name__ for c in capabilities]}"
            )
        else:
            # Abstract class - log for debugging
            logger.debug(
                f"Skipping registration for {name} - abstract methods remaining: "
                f"{new_class.__abstractmethods__}"
            )
        
        return new_class


def list_widgets_with_capability(capability: Type) -> list[Type]:
    """
    Find all widgets that implement a specific ABC.
    
    Args:
        capability: The ABC class to search for (e.g., ValueGettable)
    
    Returns:
        List of widget classes implementing the ABC
    
    Example:
        >>> from pyqt_reactive.protocols import PlaceholderCapable
        >>> widgets = list_widgets_with_capability(PlaceholderCapable)
        >>> print([w.__name__ for w in widgets])
        ['LineEditAdapter', 'SpinBoxAdapter', 'ComboBoxAdapter']
    """
    return [
        widget_class
        for widget_class, capabilities in WIDGET_CAPABILITIES.items()
        if capability in capabilities
    ]


_ProtocolT = TypeVar("_ProtocolT")


def _require_protocol(widget: Any, protocol: type[_ProtocolT], method_name: str) -> _ProtocolT:
    if not isinstance(widget, protocol):
        raise TypeError(
            f"Widget {type(widget).__name__} does not implement {protocol.__name__} ABC. "
            f"Add {protocol.__name__} to widget's base classes and implement {method_name}() method."
        )
    return widget


class WidgetOperations:
    """Centralized widget operations using explicit ABC dispatch."""

    @staticmethod
    def get_value(widget: Any) -> Any:
        return _require_protocol(widget, ValueGettable, "get_value").get_value()

    @staticmethod
    def set_value(widget: Any, value: Any) -> None:
        _require_protocol(widget, ValueSettable, "set_value").set_value(value)

    @staticmethod
    def set_placeholder(widget: Any, text: str) -> None:
        _require_protocol(widget, PlaceholderCapable, "set_placeholder").set_placeholder(text)

    @staticmethod
    def connect_change_signal(widget: Any, callback: Callable[[Any], None]) -> None:
        _require_protocol(widget, ChangeSignalEmitter, "connect_change_signal").connect_change_signal(callback)

    @staticmethod
    def get_all_value_widgets(container: Any) -> list:
        """Return all child widgets implementing ValueGettable ABC."""
        widget_types = tuple(WIDGET_IMPLEMENTATIONS.values())
        collected = list(container.findChildren(widget_types)) if widget_types else []
        try:
            from PySide6.QtCore import QObject

            for widget in container.findChildren(QObject):
                if isinstance(widget, ValueGettable):
                    collected.append(widget)
        except Exception:
            pass

        seen_ids: set[int] = set()
        value_widgets = []
        for widget in collected:
            wid = id(widget)
            if wid in seen_ids:
                continue
            seen_ids.add(wid)
            if isinstance(widget, ValueGettable):
                value_widgets.append(widget)
        return value_widgets
