"""Headless Qt round-trip test for ``QtSourceDocumentStudioWindow``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from formbridge.connection import EndpointConnectionSpec
from formbridge.forms.declared_fields import FormPage
from formbridge.forms.source_document_studio import SourceDocumentController
from pycodify import SourceDocument
from PySide6.QtWidgets import QApplication

from pyqt_reactive.forms.source_document_studio import QtSourceDocumentStudioWindow

MAIN_PAGE = FormPage("Main")


@dataclass
class SampleQtStudioDoc(SourceDocument):
    label: Annotated[str, MAIN_PAGE] = "exp1"
    steps: Annotated[int, MAIN_PAGE] = 12
    endpoint: Annotated[EndpointConnectionSpec, MAIN_PAGE] = field(
        default_factory=lambda: EndpointConnectionSpec(host="127.0.0.1", port=7791)
    )


def test_qt_source_document_studio_roundtrip(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    ctrl = SourceDocumentController(SampleQtStudioDoc)
    win = QtSourceDocumentStudioWindow(
        ctrl,
        pages=(MAIN_PAGE,),
        window_title="Sample Qt Studio",
        profiles_dir=tmp_path,
    )
    edited = win.current_script_editor_text().replace("label = 'exp1'", "label = 'exp2'")
    win.set_script_editor_text(edited)
    assert win.apply_editor_script() is True
    assert ctrl.current_document().label == "exp2"
    win.toggle_host_switcher()
    win.reset_studio_defaults()
    assert ctrl.current_document().label == "exp1"
    win.close()
