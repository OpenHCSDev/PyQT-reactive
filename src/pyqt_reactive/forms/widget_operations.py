"""Centralized widget operations using fail-loud ABC dispatch."""

from typing import Any, Callable, TypeVar

from pyqt_reactive.protocols import (
    ChangeSignalEmitter,
    PlaceholderCapable,
    ValueGettable,
    ValueSettable,
)
from pyqt_reactive.forms.widget_registry import WIDGET_IMPLEMENTATIONS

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
