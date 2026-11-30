"""Fields whose admissible values are declared as AnnotationChoices metadata."""

from __future__ import annotations

from typing import Annotated

import pytest
from python_introspect import AnnotationChoices


class _Kind:
    pass


class _Alpha(_Kind):
    pass


class _Beta(_Kind):
    pass


class _KindChoices(AnnotationChoices):
    def choices(self) -> tuple[object, ...]:
        return (_Alpha, _Beta)

    def label(self, choice: object) -> str:
        return choice.__name__.strip("_").lower()


SCALAR = Annotated[type[_Kind] | None, _KindChoices()]
MULTIPLE = Annotated[list[type[_Kind]], _KindChoices()]


def test_scalar_choice_field_renders_declared_choices(qapp):
    from pyqt_reactive.forms.widget_strategies import create_pyqt6_widget

    widget = create_pyqt6_widget("kind", SCALAR, _Beta, "kind")

    assert tuple(widget.itemText(index) for index in range(widget.count())) == (
        "Default",
        "alpha",
        "beta",
    )
    assert widget.currentData() is _Beta


def test_multiple_choice_field_renders_checkbox_per_choice(qapp):
    from pyqt_reactive.forms.widget_strategies import create_pyqt6_widget

    widget = create_pyqt6_widget("kinds", MULTIPLE, [_Alpha], "kinds")

    assert [checkbox.text() for checkbox in widget.checkbox_widgets()] == [
        "alpha",
        "beta",
    ]
    assert widget.get_value() == [_Alpha]


def test_choice_values_convert_from_choices_and_labels() -> None:
    from formbridge.forms.parameter_form_service import ParameterFormService

    service = ParameterFormService()

    assert service.convert_value_to_type(_Alpha, SCALAR, "kind") is _Alpha
    assert service.convert_value_to_type("beta", SCALAR, "kind") is _Beta
    assert service.convert_value_to_type(["alpha", _Beta], MULTIPLE, "kinds") == [
        _Alpha,
        _Beta,
    ]
    with pytest.raises(ValueError):
        service.convert_value_to_type("gamma", SCALAR, "kind")


def test_scalar_class_choice_placeholder_shows_declared_label(qapp):
    from pyqt_reactive.forms.widget_strategies import PLACEHOLDER_RENDERER, create_pyqt6_widget

    widget = create_pyqt6_widget("kind", SCALAR, None, "kind")
    PLACEHOLDER_RENDERER.apply_combobox(widget, f"Default: {_Beta}")

    assert widget.currentIndex() == -1
    assert widget._placeholder == "beta"


class _WalkingChoices(AnnotationChoices):
    """A choice set whose whole enumeration costs one walk, like a provider-driven model
    catalog: a form labels it from that one enumeration, never row by row."""

    walks = 0

    def choices(self) -> tuple[object, ...]:
        return tuple(choice for _, choice in self.labelled_choices())

    def labelled_choices(self) -> tuple[tuple[str, object], ...]:
        type(self).walks += 1
        return (("alpha", _Alpha), ("beta", _Beta))

    def label(self, choice: object) -> str:
        return dict((value, text) for text, value in self.labelled_choices())[choice]


@pytest.mark.parametrize("annotation, value", [
    (Annotated[type[_Kind] | None, _WalkingChoices()], _Beta),
    (Annotated[list[type[_Kind]], _WalkingChoices()], [_Alpha]),
])
def test_a_choice_field_is_labelled_from_one_enumeration(qapp, annotation, value):
    from pyqt_reactive.forms.widget_strategies import create_pyqt6_widget

    _WalkingChoices.walks = 0
    create_pyqt6_widget("kind", annotation, value, "kind")
    assert _WalkingChoices.walks == 1
