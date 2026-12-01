"""An inherited choice previews as the label of the item holding it, found by the value."""

from __future__ import annotations


class Low:
    """A declared choice whose value is a class, as declared families are."""


class High:
    pass


def combo():
    from pyqt_reactive.widgets.no_scroll_spinbox import NoScrollComboBox

    widget = NoScrollComboBox()
    widget.addItem("Low effort", Low)
    widget.addItem("High effort", High)
    return widget


def test_an_inherited_choice_previews_its_item_label_whatever_the_wording_says(qapp):
    from pyqt_reactive.forms.widget_strategies import PySide6WidgetEnhancer

    widget = combo()
    # The host words values its own way ("low"); the item is found by the value itself.
    PySide6WidgetEnhancer.apply_placeholder_with_value(widget, Low, "low")
    assert widget.currentIndex() == -1 and widget.get_value() is None
    assert widget._placeholder == "Low effort"
    PySide6WidgetEnhancer.apply_placeholder_with_value(widget, High, "high")
    assert widget._placeholder == "High effort"


def test_an_inherited_value_no_item_holds_previews_as_itself(qapp):
    from pyqt_reactive.forms.widget_strategies import PySide6WidgetEnhancer

    widget = combo()
    PySide6WidgetEnhancer.apply_placeholder_with_value(widget, "medium", "medium")
    assert widget.currentIndex() == -1 and widget._placeholder == "medium"
