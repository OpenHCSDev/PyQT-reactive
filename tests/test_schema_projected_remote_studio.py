"""Offscreen Qt verification of schema-projected QtRemoteFormGenWindow(None, ...)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from formbridge.forms.source_document_studio import SourceDocumentController
from pycodify import SourceDocument
from PySide6.QtWidgets import QApplication
from python_introspect.nominal import DeclaredRecord
from zmqruntime.remote_access import HeldUiProfiles

from pyqt_reactive.remote_studio import QtRemoteFormGenWindow


class _DockMode(Enum):
    BLIND = "blind"
    SITE = "site"


@dataclass(frozen=True)
class _RemotePhysicsDoc(SourceDocument, DeclaredRecord):
    complex_id: str = "3k99"
    max_conformers: int = 24
    step_size: float = 0.25
    mode: _DockMode = _DockMode.BLIND


def test_schema_projected_qt_remote_window_edits_and_applies_source(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    ctrl = SourceDocumentController(_RemotePhysicsDoc)
    svc = ctrl.to_remote_service(title="Remote Physics Studio")
    store = HeldUiProfiles(service_namespace="dqdock", state_root=tmp_path)

    win: QtRemoteFormGenWindow[DeclaredRecord] = QtRemoteFormGenWindow(
        None,
        svc.local_access(),
        profile_store=store,
        window_title="Remote Physics Studio",
        subscribe_observations=False,
    )
    try:
        win._object_state.update_parameter("max_conformers", 36)
        assert svc.current_config().max_conformers == 36

        win.apply_source_text("complex_id = '7zl5'\nmax_conformers = 40\n")
        assert svc.current_config().complex_id == "7zl5"
        assert svc.current_config().max_conformers == 40
    finally:
        win.close()
