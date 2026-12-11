"""Select a declared member and edit its fields on the owning form's state."""

from collections.abc import Callable
from inspect import signature

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout, QWidget,
)
from python_introspect import (
    UnifiedParameterAnalyzer, optional_member_type, resolve_annotated,
    validate_annotation_value,
)
from python_introspect.jsonable import class_tag

from pyqt_reactive.forms.widget_creation_types import WidgetBuildContext
from pyqt_reactive.forms.widget_dispatcher import WidgetDispatcher
from pyqt_reactive.protocols import (
    ChangeSignalEmitter, CurrentValueValidatable, ValueGettable, ValueSettable,
)
from pyqt_reactive.protocols.widget_adapters import PlaceholderStateMixin, PyQtWidgetMeta


class MemberConstructionDialog(QDialog):
    """Collect constructor arguments before replacing a valid member value."""

    def __init__(self, ctx: WidgetBuildContext, member: type, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Create {class_tag(member)}")
        self._ctx = ctx
        self._member = member
        self._declarations = UnifiedParameterAnalyzer.analyze(member)
        self._widgets: dict[str, QWidget] = {}
        self.value: object | None = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        for name, declaration in self._declarations.items():
            widget = ctx.manager._widget_creator(
                name, declaration.param_type, declaration.default_value,
                f"{ctx.field_ids['widget_id']}.constructor.{name}", None,
            )
            self._widgets[name] = widget
            form.addRow(name, widget)
        self._feedback = QLabel(self)
        self._feedback.setWordWrap(True)
        layout.addWidget(self._feedback)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self) -> None:
        arguments: dict[str, object] = {}
        try:
            for name, declaration in self._declarations.items():
                value = self._ctx.manager.service.convert_value_to_type(
                    WidgetDispatcher.get_value(self._widgets[name]),
                    declaration.param_type, name,
                )
                validate_annotation_value(declaration.param_type, value, path=name)
                arguments[name] = value
            self.value = self._member(**arguments)
        except (TypeError, ValueError) as error:
            self._feedback.setText(str(error))
            return
        super().accept()


class MemberValueControl(PlaceholderStateMixin, ValueGettable, ValueSettable, ChangeSignalEmitter, CurrentValueValidatable):
    """The value, change and validation contracts of a member editor."""


class MemberFamilyWidget(MemberValueControl, QWidget, metaclass=PyQtWidgetMeta):
    """A member selector and a disposable scoped view of the same ObjectState."""

    changed = Signal(object)

    def __init__(self, ctx: WidgetBuildContext) -> None:
        super().__init__(ctx.manager.parent())
        self._ctx = ctx
        self._path = ctx.manager._object_state_path_for_field(ctx.param_info.name).value
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._selector = QComboBox(self)
        if optional_member_type(resolve_annotated(ctx.param_info.type)) is not None:
            self._selector.addItem("None", None)
        for member in ctx.param_info.member_family.members():
            self._selector.addItem(class_tag(member), member)
        self._layout.addWidget(self._selector)
        self._payload: QWidget | None = None
        self.set_value(self.get_value())
        self._selector.currentIndexChanged.connect(self._select_member)

    def get_value(self) -> object:
        return self._ctx.manager.state.get_resolved_value(self._path)

    def set_value(self, value: object) -> None:
        member = None if value is None else type(value)
        index = self._selector.findData(member)
        if index < 0:
            raise TypeError(f"{member!r} is not admitted by {self._ctx.param_info.type!r}")
        was_blocked = self._selector.blockSignals(True)
        self._selector.setCurrentIndex(index)
        self._selector.blockSignals(was_blocked)
        nested = self._ctx.manager.nested_managers.get(self._ctx.param_info.name)
        if nested is not None and nested.function_target is member:
            return
        self._dispose_payload()
        if value is not None:
            nested = self._ctx.manager._create_nested_form_inline(
                self._ctx.param_info.name, member, value,
            )
            self._payload = nested.build_form()
            self._layout.addWidget(self._payload)

    def _dispose_payload(self) -> None:
        nested = self._ctx.manager.nested_managers.pop(self._ctx.param_info.name, None)
        if nested is not None:
            nested.dispose()
            nested.deleteLater()
        if self._payload is not None:
            self._layout.removeWidget(self._payload)
            self._payload.deleteLater()
            self._payload = None

    def _select_member(self, _index: int) -> None:
        member = self._selector.currentData()
        current = self.get_value()
        if (current is None and member is None) or type(current) is member:
            return
        if member is None:
            value = None
        else:
            try:
                signature(member).bind()
            except TypeError:
                dialog = MemberConstructionDialog(self._ctx, member, self)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    self.set_value(current)
                    dialog.deleteLater()
                    return
                value = dialog.value
                dialog.deleteLater()
            else:
                value = member()
        self._dispose_payload()
        self.changed.emit(value)
        self.set_value(self.get_value())

    def connect_change_signal(self, callback: Callable) -> None:
        self.changed.connect(callback)

    def disconnect_change_signal(self, callback: Callable) -> None:
        self.changed.disconnect(callback)

    def validate_current_value(self) -> None:
        validate_annotation_value(self._ctx.param_info.type, self.get_value(), path=self._path)
