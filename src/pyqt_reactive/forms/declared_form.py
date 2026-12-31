"""Qt form rendered directly from ``ObjectState`` declarations via ``formbridge``."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator

from formbridge.forms.declared_fields import DeclaredField, DeclaredViews, FormPage
from formbridge.forms.form_following import (
    FollowedFieldView,
    FollowedGroupView,
    FollowedMemberGroupView,
    FollowedMemberSequenceView,
    FollowedValueView,
    FollowingForm,
    is_exact_member_instance,
)
from formbridge.forms.parameter_info_types import (
    DirectDataclassInfo,
    MemberFamilyInfo,
    MemberFamilySequenceInfo,
    ParameterInfo,
)
from objectstate import DottedFieldPath, ObjectState
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pyqt_reactive.forms.declared_editors import QtValueEditor
from pyqt_reactive.protocols.widget_adapters import PyQtWidgetMeta
from pyqt_reactive.theming import ColorScheme, StatusColorRole
from pyqt_reactive.widgets.status_line import NoticeLine


def _clear_box_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()


class FormColumn(QVBoxLayout):
    """Form content stays together at the top instead of stretching its rows."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignTop)


class UnpaddedFormColumn(FormColumn):
    """A row or whole form has no padding inside its enclosing page."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)


class DeclaredPart(FollowedFieldView, DeclaredViews):
    """One part of a declared form; the kind of field it shows chooses the member."""

    def qt_editors(self) -> Iterator[tuple[str, QtValueEditor]]:
        return iter(())

    @classmethod
    def of(
        cls,
        state: ObjectState,
        parent: str,
        color_scheme: ColorScheme,
        *,
        page: FormPage | None = None,
    ) -> list[DeclaredPart]:
        return [
            cls.showing(type(parameter).__mro__)(declared, color_scheme)
            for declared, parameter in FollowedFieldView.for_state(state, parent, page=page)
        ]


class DeclaredRow(
    DeclaredPart,
    FollowedValueView,
    QWidget,
    metaclass=PyQtWidgetMeta,
    shows=(ParameterInfo,),
):
    """A field with one value: its label over its editor, and the editor's refusal under it,
    kept for as long as the editor holds the refused text."""

    changed_mark = " ●"

    def __init__(self, field: DeclaredField, color_scheme: ColorScheme) -> None:
        super().__init__()
        self.field = field
        self.editor = QtValueEditor.declared_for(field)
        self.label = QLabel(field.label)
        self.label.setWordWrap(True)
        self.help_label = QLabel(field.help, self)
        self.help_label.setWordWrap(True)
        self.help_label.setVisible(bool(field.help))
        self.feedback = NoticeLine(color_scheme)
        self.editor.feedback_changed.connect(self.show_feedback)
        layout = UnpaddedFormColumn(self)
        layout.addWidget(self.label)
        layout.addWidget(self.help_label)
        layout.addWidget(self.editor)
        layout.addWidget(self.feedback)

    def mark(self, changed: bool) -> None:
        self.label.setText(self.field.label + (self.changed_mark if changed else ""))

    def show_feedback(self, text: str) -> None:
        self.feedback.show_status(text, StatusColorRole.ERROR)
        self.feedback.setVisible(bool(text))

    @property
    def refused(self) -> bool:
        """Whether the editor is holding a refusal of what was typed."""
        return bool(self.feedback.text())

    def qt_editors(self) -> Iterator[tuple[str, QtValueEditor]]:
        yield (self.field.path.value, self.editor)

    def filter(self, term: str) -> bool:
        shown = super().filter(term)
        self.setVisible(shown)
        return shown


class DeclaredGroupBox(FollowedGroupView, DeclaredPart, QGroupBox, metaclass=PyQtWidgetMeta):
    """Qt ``QGroupBox`` backing composite ``FollowedGroupView`` form sections."""

    parts: list[DeclaredPart]

    def set_group_visible(self, visible: bool) -> None:
        self.setVisible(visible)

    def qt_editors(self) -> Iterator[tuple[str, QtValueEditor]]:
        for part in self.parts:
            yield from part.qt_editors()


class DeclaredGroup(
    DeclaredGroupBox,
    metaclass=PyQtWidgetMeta,
    shows=(DirectDataclassInfo,),
):
    """A nested dataclass field: its title over the rows of its own fields."""

    def __init__(self, field: DeclaredField, color_scheme: ColorScheme) -> None:
        super().__init__(field.label)
        self.field = field
        self.setToolTip(field.help)
        self.parts = DeclaredPart.of(field.state, field.path.value, color_scheme)
        layout = FormColumn(self)
        for part in self.parts:
            layout.addWidget(part)


class DeclaredMemberGroup(
    FollowedMemberGroupView,
    DeclaredGroupBox,
    metaclass=PyQtWidgetMeta,
    shows=(MemberFamilyInfo,),
):
    """Polymorphic ``MemberFamilyInfo`` group: concrete-subtype selector over live child rows."""

    def __init__(self, field: DeclaredField, color_scheme: ColorScheme) -> None:
        super().__init__(field.label)
        self.field = field
        self._color_scheme = color_scheme
        self.setToolTip(field.help)
        self._outer_layout = FormColumn(self)
        self.selector = QComboBox(self)
        for label, member_cls in self.member_options():
            self.selector.addItem(label, userData=member_cls)
        self._rendered_member_type: type | None = self.active_member_type()
        self.sync_member_selector(self._rendered_member_type)
        self._outer_layout.addWidget(self.selector)
        self._children_box = QWidget(self)
        self._children_layout = UnpaddedFormColumn(self._children_box)
        self._outer_layout.addWidget(self._children_box)
        self.parts: list[DeclaredPart] = []
        self.rebuild_member_parts()
        self.selector.currentIndexChanged.connect(self._on_combo_changed)

    def sync_member_selector(self, active: type | None) -> None:
        self.selector.blockSignals(True)
        for idx in range(self.selector.count()):
            if self.selector.itemData(idx) is active:
                self.selector.setCurrentIndex(idx)
                break
        self.selector.blockSignals(False)

    def rebuild_member_parts(self) -> None:
        for part in self.parts:
            part.close_nested_states()
        _clear_box_layout(self._children_layout)
        self._rendered_member_type = self.active_member_type()
        if not self._rendered_member_type:
            self.parts = []
            self._children_box.setVisible(False)
            return
        self.parts = DeclaredPart.of(self.field.state, self.field.path.value, self._color_scheme)
        for part in self.parts:
            self._children_layout.addWidget(part)
        self._children_box.setVisible(bool(self.parts))

    def _on_combo_changed(self, index: int) -> None:
        if index < 0:
            return
        chosen = self.selector.itemData(index)
        if inspect.isclass(chosen):
            self.select_member_type(chosen)
        else:
            self.clear_member()


class DeclaredMemberSequenceGroup(
    FollowedMemberSequenceView,
    DeclaredGroupBox,
    metaclass=PyQtWidgetMeta,
    shows=(MemberFamilySequenceInfo,),
):
    """Homogeneous ``tuple[MemberFamily, ...]`` / ``list[MemberFamily]`` per-item polymorphic sub-
    forms.
    """

    def __init__(self, field: DeclaredField, color_scheme: ColorScheme) -> None:
        super().__init__(field.label)
        self.field = field
        self._color_scheme = color_scheme
        self.setToolTip(field.help)
        self._outer_layout = FormColumn(self)

        add_bar_box = QWidget(self)
        add_bar = QHBoxLayout(add_bar_box)
        add_bar.setContentsMargins(0, 0, 0, 0)
        self.add_selector = QComboBox(add_bar_box)
        for label, member_cls in self.member_choices():
            self.add_selector.addItem(label, userData=member_cls)
        self.add_button = QPushButton("+ Add", add_bar_box)
        self.add_button.clicked.connect(self._on_add_clicked)
        add_bar.addWidget(self.add_selector, stretch=1)
        add_bar.addWidget(self.add_button)
        self._outer_layout.addWidget(add_bar_box)

        self._items_box = QWidget(self)
        self._items_layout = UnpaddedFormColumn(self._items_box)
        self._outer_layout.addWidget(self._items_box)

        self.item_forms: list[DeclaredForm] = []
        self._item_states: list[ObjectState] = []
        self._item_callbacks: list[Callable[[set[str]], None]] = []
        self.rebuild_sequence_items()

    def qt_editors(self) -> Iterator[tuple[str, QtValueEditor]]:
        return iter(())

    def _on_add_clicked(self) -> None:
        idx = self.add_selector.currentIndex()
        if idx >= 0:
            chosen = self.add_selector.itemData(idx)
            if inspect.isclass(chosen):
                self.append_member(chosen)

    def rebuild_sequence_items(self) -> None:
        self.detach_sequence_item_states()
        self.item_forms = []
        _clear_box_layout(self._items_layout)
        items = self.sequence_items()
        choices = self.member_choices()
        for idx, item in enumerate(items):
            card = QGroupBox(f"#{idx + 1} · {type(item).__name__}", self._items_box)
            card_layout = FormColumn(card)
            toolbar_box = QWidget(card)
            toolbar = QHBoxLayout(toolbar_box)
            toolbar.setContentsMargins(0, 0, 0, 0)
            type_combo = QComboBox(toolbar_box)
            for c_idx, (label, member_cls) in enumerate(choices):
                type_combo.addItem(label, userData=member_cls)
                if is_exact_member_instance(item, member_cls):
                    type_combo.setCurrentIndex(c_idx)
            type_combo.currentIndexChanged.connect(
                lambda combo_idx, i=idx, cb=type_combo: self._on_item_type_changed(i, cb, combo_idx)
            )
            up_btn = QPushButton("↑", card)
            up_btn.setEnabled(idx > 0)
            up_btn.clicked.connect(lambda _checked=False, i=idx: self.move_item(i, -1))
            down_btn = QPushButton("↓", card)
            down_btn.setEnabled(idx + 1 < len(items))
            down_btn.clicked.connect(lambda _checked=False, i=idx: self.move_item(i, 1))
            rm_btn = QPushButton("✕", card)
            rm_btn.clicked.connect(lambda _checked=False, i=idx: self.remove_item(i))
            toolbar.addWidget(type_combo, stretch=1)
            toolbar.addWidget(up_btn)
            toolbar.addWidget(down_btn)
            toolbar.addWidget(rm_btn)
            card_layout.addWidget(toolbar_box)

            item_state, cb = self.create_bound_item_state(idx)
            self._item_states.append(item_state)
            self._item_callbacks.append(cb)
            sub_form = DeclaredForm(item_state, self._color_scheme)
            self.item_forms.append(sub_form)
            card_layout.addWidget(sub_form)
            self._items_layout.addWidget(card)

    def _on_item_type_changed(self, index: int, combo: QComboBox, combo_idx: int) -> None:
        if combo_idx >= 0:
            chosen = combo.itemData(combo_idx)
            if inspect.isclass(chosen):
                self.change_item_type(index, chosen)


class DeclaredForm(FollowingForm, QWidget):
    """Every shown field of one ObjectState, followed while the form is open.

    The form follows its state from construction; whoever closes it calls
    ``leave_state`` first, so no late change paints a closed form.
    """

    def __init__(
        self,
        state: ObjectState,
        color_scheme: ColorScheme | None = None,
        parent: QWidget | None = None,
        *,
        page: FormPage | None = None,
    ) -> None:
        super().__init__(parent)
        scheme = color_scheme or ColorScheme()
        self.state = state
        self.page = page
        self.parts = DeclaredPart.of(state, "", scheme, page=page)
        layout = UnpaddedFormColumn(self)
        self._qt_editors: dict[str, QtValueEditor] = {}
        for part in self.parts:
            layout.addWidget(part)
        self.build_index()
        self.follow_state()

    def build_index(self) -> None:
        super().build_index()
        self._qt_editors = dict(pair for part in self.parts for pair in part.qt_editors())

    def editor(self, path: DottedFieldPath) -> QtValueEditor:
        return self._qt_editors[path.value]
