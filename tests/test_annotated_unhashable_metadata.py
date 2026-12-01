"""An annotation carrying unhashable metadata still gets the editor of the type it wraps."""

from __future__ import annotations

from typing import Annotated


class Advertised:
    """Metadata holding a mutable model, as an agent's advertised setting does."""

    __hash__ = None

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Advertised)


def test_an_annotated_type_with_unhashable_metadata_resolves_to_its_type(qapp):
    from pyqt_reactive.forms.widget_strategies import create_pyqt6_widget

    widget = create_pyqt6_widget("model", Annotated[str, Advertised()], "local/first", "model")
    assert widget is not None
