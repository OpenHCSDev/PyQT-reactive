"""Headless Qt tests for polymorphic DeclaredMemberGroup, registered class choices, and Path/Tuple editors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from metaclass_registry import AutoRegisterMeta
from objectstate import ObjectState, set_base_config_type
from PySide6.QtWidgets import QApplication

from pyqt_reactive.forms.declared_editors import QtChoicesEditor
from pyqt_reactive.forms.declared_form import DeclaredForm, DeclaredMemberGroup
from pyqt_reactive.theming import ColorScheme


class UnboundModel(ABC):
    @abstractmethod
    def mode(self) -> str: ...


@dataclass(frozen=True)
class VacuumUnbound(UnboundModel):
    def mode(self) -> str:
        return "vacuum"


@dataclass(frozen=True)
class WcaUnbound(UnboundModel):
    cutoff_angstrom: float = 4.2
    scale: float = 0.8

    def mode(self) -> str:
        return "wca"


@dataclass(frozen=True)
class FullUnbound(UnboundModel):
    dielectric: float = 80.0
    scale: float = 0.8

    def mode(self) -> str:
        return "full"


class RegisteredMetric(metaclass=AutoRegisterMeta):
    __registry_key__ = "metric_id"


class RmsdMetric(RegisteredMetric):
    metric_id = "rmsd"


class EnergyMetric(RegisteredMetric):
    metric_id = "energy"


@dataclass
class QtSampleDoc:
    unbound: UnboundModel = WcaUnbound()
    metric_cls: type[RegisteredMetric] = RmsdMetric
    box_xyz: tuple[float, float, float] | None = (10.0, 10.0, 10.0)
    out_path: Path = Path("/tmp/qt_out")


def test_qt_declared_form_polymorphic_member_group_and_registered_class() -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    set_base_config_type(QtSampleDoc)
    state = ObjectState(QtSampleDoc())
    form = DeclaredForm(state, ColorScheme())
    try:
        assert "unbound.cutoff_angstrom" in form.values
        assert isinstance(form.values["metric_cls"].editor, QtChoicesEditor)

        state.update_parameter("unbound.scale", 0.65)
        groups = [p for p in form.parts if isinstance(p, DeclaredMemberGroup)]
        assert len(groups) == 1
        group = groups[0]
        idx = group.selector.findData(FullUnbound)
        assert idx >= 0
        group.selector.setCurrentIndex(idx)

        obj = state.to_resolved_object()
        assert isinstance(obj.unbound, FullUnbound)
        assert obj.unbound.scale == 0.65
        assert "unbound.dielectric" in form.values
        assert "unbound.cutoff_angstrom" not in form.values

        # External swap to 0-field VacuumUnbound
        state.update_parameter("unbound", VacuumUnbound())
        assert isinstance(state.to_resolved_object().unbound, VacuumUnbound)
        assert not any(k.startswith("unbound.") for k in form.values)
    finally:
        form.leave_state()


@dataclass(frozen=True)
class MultiStageConfig:
    pipeline: tuple[UnboundModel, ...] = ()


def test_declared_member_sequence_group_interactive_crud() -> None:
    from pyqt_reactive.forms.declared_form import DeclaredMemberSequenceGroup

    app = QApplication.instance() or QApplication([])
    assert app is not None
    set_base_config_type(MultiStageConfig)
    state = ObjectState(MultiStageConfig())
    form = DeclaredForm(state, ColorScheme())
    try:
        seq_groups = form.findChildren(DeclaredMemberSequenceGroup)
        assert len(seq_groups) == 1
        sg = seq_groups[0]
        assert len(sg.item_forms) == 0

        wca_idx = sg.add_selector.findData(WcaUnbound)
        sg.add_selector.setCurrentIndex(wca_idx)
        sg.add_button.click()
        full_idx = sg.add_selector.findData(FullUnbound)
        sg.add_selector.setCurrentIndex(full_idx)
        sg.add_button.click()

        assert len(sg.item_forms) == 2
        assert len(state.to_resolved_object().pipeline) == 2

        sg.item_forms[0].state.update_parameter("cutoff_angstrom", 5.5)
        assert state.to_resolved_object().pipeline[0] == WcaUnbound(cutoff_angstrom=5.5, scale=0.8)

        sg.change_item_type(0, FullUnbound)
        assert state.to_resolved_object().pipeline[0] == FullUnbound(dielectric=80.0, scale=0.8)

        sg.remove_item(0)
        assert len(sg.item_forms) == 1
        assert isinstance(state.to_resolved_object().pipeline[0], FullUnbound)
    finally:
        form.leave_state()
