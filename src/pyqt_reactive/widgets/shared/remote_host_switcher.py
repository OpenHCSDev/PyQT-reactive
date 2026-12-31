"""EGL-safe inline Qt host switcher, manual address entry, and nominal remediation controls.

Composes ``formbridge.remote_host`` plain-``type``-metaclass behavior parents
(``HostAddressEntry``, ``HostListing``, ``HostPickerHost``) with PySide6 widgets
(``QLineEdit``, ``QFrame``) via TOSEM Paper 1 Rung-5 cooperative multiple inheritance.
All panels render inline inside their parent window rather than opening top-level
``QDialog`` or ``QMenu`` windows so single-EGL-surface mobile compositors (Android)
never deadlock.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path

from formbridge.remote_host import (
    BoundRemediationOption,
    DiscoveryAnswer,
    HostAddressEntry,
    HostConnectDecision,
    HostListing,
    HostPickerHost,
    HostPickerRow,
    host_connect_decision,
    host_switcher_discovery_prompt,
    host_switcher_failure_prompt,
)
from metaclass_registry.mro_dispatch import MroDispatch, handles
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent
from pyqt_reactive.widgets.layout_metrics import drain_layout_items
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from zmqruntime.remote_access import AskedPeerProfile, HoldingPeerProfile

from pyqt_reactive.theming import ColorScheme
from pyqt_reactive.theming.color_scheme_resolution import WidgetTheme
from pyqt_reactive.widgets.shared.manager_ui_scaffold import ManagerHeaderParts


def _ignore_pasted_text(_raw_text: str) -> None:
    return None


class QtHostAddress(HostAddressEntry, QLineEdit):
    """Manual remote host entry combining ``HostAddressEntry`` with ``QLineEdit``."""

    def __init__(
        self,
        host: HostPickerHost,
        *,
        color_scheme: ColorScheme | None = None,
        apply_stylesheet: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._host = host
        self.setPlaceholderText(self.address_placeholder)
        if apply_stylesheet:
            scheme = WidgetTheme.from_optional(color_scheme).scheme
            self.setStyleSheet(scheme.styles.generate_text_input_style())
        self.returnPressed.connect(self._on_return_pressed)

    def _on_return_pressed(self) -> None:
        self.submit_address(self._host)

    def typed_address(self) -> str:
        return self.text()

    def clear_address(self) -> None:
        self.clear()


class QtProfilePastePanel(QFrame):
    """Inline ``QFrame`` editor for pasting a ``UiConnectionProfile`` JSON payload."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        color_scheme: ColorScheme | None = None,
        prompt_text: str = "Paste the connection profile JSON offered by the remote host:",
    ) -> None:
        super().__init__(parent)
        scheme = WidgetTheme.from_optional(color_scheme).scheme
        self._submit: Callable[[str], object] = _ignore_pasted_text
        self.setObjectName("qt-profile-paste-panel")
        self.setFrameShape(QFrame.Shape.StyledPanel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self.prompt_label = QLabel(prompt_text, self)
        self.prompt_label.setWordWrap(True)
        layout.addWidget(self.prompt_label)

        self._editor = QPlainTextEdit(self)
        self._editor.setPlaceholderText("{...profile JSON...}")
        self._editor.setMinimumHeight(110)
        self._editor.setStyleSheet(scheme.styles.generate_text_input_style())
        layout.addWidget(self._editor, 1)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(6)

        button_style = scheme.styles.generate_button_style()
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setStyleSheet(button_style)
        self.cancel_button.clicked.connect(self.cancel_paste)
        self.submit_button = QPushButton("Hold profile", self)
        self.submit_button.setStyleSheet(button_style)
        self.submit_button.clicked.connect(self.submit_paste)

        button_row.addWidget(self.cancel_button)
        button_row.addStretch(1)
        button_row.addWidget(self.submit_button)
        layout.addLayout(button_row)
        self.hide()

    def open_for(self, submit: Callable[[str], object]) -> None:
        """Clear prior input, bind ``submit``, and reveal this inline paste panel."""
        self._submit = submit
        self._editor.clear()
        self.show()
        self._editor.setFocus()

    def editor_text(self) -> str:
        return self._editor.toPlainText()

    def set_editor_text(self, text: str) -> None:
        self._editor.setPlainText(text)

    def cancel_paste(self) -> None:
        self._submit = _ignore_pasted_text
        self._editor.clear()
        self.hide()

    def submit_paste(self) -> None:
        callback, self._submit = self._submit, _ignore_pasted_text
        raw_text = self._editor.toPlainText()
        self._editor.clear()
        self.hide()
        callback(raw_text)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_paste()
            event.accept()
            return
        super().keyPressEvent(event)


class QtHostPickerHost(HostPickerHost):
    """Plain-``type``-metaclass Qt host-picker capability mixin.

    Provides clipboard integration, active ``HostListing`` / ``QtHostSwitcher``
    registration, discovery broadcast, and nominal refusal-vs-offer routing so
    any ``QWidget`` or ``QMainWindow`` cooperatively inherits full host switching
    without Shiboken metaclass conflicts.
    """

    _host_listings: tuple[HostListing, ...] = ()
    _host_switchers: tuple[QtHostSwitcher, ...] = ()

    def copy_to_clipboard(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    def register_host_listing(self, listing: HostListing) -> None:
        if listing not in self._host_listings:
            self._host_listings = (*self._host_listings, listing)

    def deregister_host_listing(self, listing: HostListing) -> None:
        if listing in self._host_listings:
            self._host_listings = tuple(
                entry for entry in self._host_listings if entry is not listing
            )

    def register_host_switcher(self, switcher: QtHostSwitcher) -> None:
        self.register_host_listing(switcher)
        if switcher not in self._host_switchers:
            self._host_switchers = (*self._host_switchers, switcher)

    def deregister_host_switcher(self, switcher: QtHostSwitcher) -> None:
        self.deregister_host_listing(switcher)
        if switcher in self._host_switchers:
            self._host_switchers = tuple(
                entry for entry in self._host_switchers if entry is not switcher
            )

    def hide_active_switchers(self) -> None:
        for switcher in self._host_switchers:
            switcher.hide_switcher()

    def discovery_answered(self, answer: DiscoveryAnswer) -> None:
        """Broadcast a ``DiscoveryAnswer`` to every registered ``HostListing``."""
        for listing in self._host_listings:
            answer.shown_in(listing)

    def discover_hosts(self) -> None:
        """Hook invoked when a ``QtHostSwitcher`` opens to trigger peer discovery."""
        return None

    def paste_profile(self, accept_json: Callable[[str], object]) -> None:
        for switcher in self._host_switchers:
            switcher.open_profile_paste(accept_json)

    def show_host_warning(self, message: str, title: str = "Remote Host") -> None:
        formatted = f"{title}: {message}" if title else message
        for switcher in self._host_switchers:
            switcher.say_failure(formatted)

    def present_connect_decision(
        self,
        decision: HostConnectDecision,
    ) -> HostConnectDecision:
        """Broadcast a ``HostConnectDecision`` across active ``QtHostSwitcher`` frames."""
        for switcher in self._host_switchers:
            switcher.present_connect_decision(decision)
        return decision

    def present_asked_peer(self, asked: AskedPeerProfile) -> Path | HostConnectDecision:
        """Hold and open an offered profile, or render nominal remediation options inline."""
        resolved = asked.hold(self.profile_store())
        handler = _AskedPeerOutcomes.handler_for(type(resolved))
        result: Path | HostConnectDecision = handler(_ASKED_PEER_OUTCOMES, resolved, self)
        return result


class QtHostSwitcher(HostListing, QFrame):
    """Inline EGL-safe ``QFrame`` host switcher over ``formbridge.remote_host.HostListing``."""

    def __init__(
        self,
        host: QtHostPickerHost,
        *,
        color_scheme: ColorScheme | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        scheme = WidgetTheme.from_optional(color_scheme).scheme
        self._host = host
        self._color_scheme = scheme
        self._rows: tuple[HostPickerRow, ...] = ()
        self._remediation_buttons: tuple[QPushButton, ...] = ()

        self.setObjectName("qt-host-switcher")
        self.setFrameShape(QFrame.Shape.StyledPanel)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        self.prompt_label = QLabel(self.initial_prompt, self)
        self.prompt_label.setWordWrap(True)
        self.prompt_label.setStyleSheet(f"color: {scheme.to_hex(scheme.text_secondary)};")
        outer.addWidget(self.prompt_label)

        self.host_tree = QTreeWidget(self)
        self.host_tree.setColumnCount(2)
        self.host_tree.setHeaderHidden(True)
        self.host_tree.setRootIsDecorated(False)
        self.host_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tree_header = self.host_tree.header()
        tree_header.setStretchLastSection(False)
        tree_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.host_tree.setStyleSheet(scheme.styles.generate_tree_widget_style())
        self.host_tree.itemClicked.connect(self._on_item_clicked)
        self.host_tree.itemActivated.connect(self._on_item_activated)
        outer.addWidget(self.host_tree, 1)

        self.remediation_frame = QFrame(self)
        self.remediation_frame.setObjectName("qt-host-remediation-bar")
        remediation_layout = QVBoxLayout(self.remediation_frame)
        remediation_layout.setContentsMargins(4, 4, 4, 4)
        remediation_layout.setSpacing(4)
        self.remediation_summary_label = QLabel("", self.remediation_frame)
        self.remediation_summary_label.setWordWrap(True)
        self.remediation_summary_label.setStyleSheet(
            f"color: {scheme.to_hex(scheme.status_warning)};"
        )
        remediation_layout.addWidget(self.remediation_summary_label)
        self._remediation_actions_row = QHBoxLayout()
        self._remediation_actions_row.setContentsMargins(0, 0, 0, 0)
        self._remediation_actions_row.setSpacing(6)
        remediation_layout.addLayout(self._remediation_actions_row)
        self.remediation_frame.hide()
        outer.addWidget(self.remediation_frame)

        self.paste_panel = QtProfilePastePanel(self, color_scheme=scheme)
        outer.addWidget(self.paste_panel)

        self.address_input = QtHostAddress(
            host,
            color_scheme=scheme,
            parent=self,
        )
        outer.addWidget(self.address_input)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addStretch(1)
        self.close_button = QPushButton("Close", self)
        self.close_button.setStyleSheet(scheme.styles.generate_button_style())
        self.close_button.clicked.connect(self.hide_switcher)
        footer.addWidget(self.close_button)
        outer.addLayout(footer)

        self.hide()

    def picker_host(self) -> QtHostPickerHost:
        return self._host

    def listed_rows(self) -> tuple[HostPickerRow, ...]:
        return self._rows

    def remediation_buttons(self) -> tuple[QPushButton, ...]:
        return self._remediation_buttons

    def show_rows(self, rows: tuple[HostPickerRow, ...]) -> None:
        self._rows = rows
        self.host_tree.clear()
        accent = self._color_scheme.to_qcolor(self._color_scheme.text_accent)
        for row in rows:
            actions = row.held_actions(self)
            action_text = actions[0].title if actions else ""
            item = QTreeWidgetItem([row.label(), action_text])
            if action_text:
                item.setForeground(1, accent)
            self.host_tree.addTopLevelItem(item)

    def say_discovery(self, found_count: int) -> None:
        self.prompt_label.setText(host_switcher_discovery_prompt(found_count))

    def say_failure(self, reason: str) -> None:
        self.prompt_label.setText(host_switcher_failure_prompt(reason))

    def clear_remediation(self) -> None:
        for button in self._remediation_buttons:
            self._remediation_actions_row.removeWidget(button)
            button.hide()
            button.setParent(None)
        drain_layout_items(self._remediation_actions_row)
        self._remediation_buttons = ()
        self.remediation_summary_label.clear()
        self.remediation_frame.hide()

    def present_connect_decision(self, decision: HostConnectDecision) -> None:
        """Render a peer connection refusal and its bound nominal remediation buttons inline."""
        self.clear_remediation()
        self.remediation_summary_label.setText(decision.summary)
        buttons = tuple(self._create_remediation_button(option) for option in decision.options)
        self._remediation_actions_row.addStretch(1)
        self._remediation_buttons = buttons
        self.remediation_frame.show()

    def _create_remediation_button(self, option: BoundRemediationOption) -> QPushButton:
        button = QPushButton(option.label, self.remediation_frame)
        button.setToolTip(option.description)
        button.setStyleSheet(self._color_scheme.styles.generate_button_style())
        button.clicked.connect(lambda _checked=False, trigger=option.trigger: trigger())
        self._remediation_actions_row.addWidget(button)
        return button

    def open_profile_paste(self, accept_json: Callable[[str], object]) -> None:
        self.paste_panel.open_for(accept_json)

    def show_switcher(self) -> None:
        self.prompt_label.setText(self.initial_prompt)
        self.clear_remediation()
        self.paste_panel.cancel_paste()
        self.relist()
        self._host.register_host_switcher(self)
        self._host.discover_hosts()
        self.show()
        self.address_input.setFocus()

    def hide_switcher(self) -> None:
        self._host.deregister_host_switcher(self)
        self.paste_panel.cancel_paste()
        self.clear_remediation()
        self.hide()

    def activate_row_at(self, index: int) -> None:
        if 0 <= index < len(self._rows):
            self._rows[index].chosen(self._host)

    def trigger_row_action_at(self, index: int) -> None:
        if 0 <= index < len(self._rows):
            actions = self._rows[index].held_actions(self)
            if actions:
                actions[0].trigger()

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        index = self.host_tree.indexOfTopLevelItem(item)
        if column == 1:
            self.trigger_row_action_at(index)
            return
        if column == 0:
            self.activate_row_at(index)

    def _on_item_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        self.activate_row_at(self.host_tree.indexOfTopLevelItem(item))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            if self.paste_panel.isVisible():
                self.paste_panel.cancel_paste()
            else:
                self.hide_switcher()
            event.accept()
            return
        super().keyPressEvent(event)


class BrowserHostSwitching(ABC):
    """Nominal presence of remote host switching on ``ZMQServerBrowserWidgetABC``."""

    @classmethod
    def from_optional(
        cls,
        host_picker: QtHostPickerHost | None,
        *,
        color_scheme: ColorScheme,
        owner: QWidget,
    ) -> BrowserHostSwitching:
        if host_picker:
            return EnabledBrowserHostSwitching(
                host_picker,
                color_scheme=color_scheme,
                owner=owner,
            )
        return DisabledBrowserHostSwitching()

    @abstractmethod
    def install_header(self, header_parts: ManagerHeaderParts) -> None:
        """Attach any header toggle controls."""

    @abstractmethod
    def wrap_top_widget(self, content: QWidget) -> QWidget:
        """Compose ``content`` beneath any inline host switcher frame."""

    @abstractmethod
    def toggle(self) -> None:
        """Toggle the inline host switcher visibility."""

    @abstractmethod
    def cleanup(self) -> None:
        """Deregister active host switching widgets on cleanup."""


class DisabledBrowserHostSwitching(BrowserHostSwitching):
    """Local-only browser state when no ``QtHostPickerHost`` is configured."""

    def install_header(self, header_parts: ManagerHeaderParts) -> None:
        del header_parts

    def wrap_top_widget(self, content: QWidget) -> QWidget:
        return content

    def toggle(self) -> None:
        return None

    def cleanup(self) -> None:
        return None


class EnabledBrowserHostSwitching(BrowserHostSwitching):
    """Configured inline ``QtHostSwitcher`` and header toggle button for a ZMQ browser."""

    def __init__(
        self,
        host_picker: QtHostPickerHost,
        *,
        color_scheme: ColorScheme,
        owner: QWidget,
    ) -> None:
        self.toggle_button = QPushButton("Hosts", owner)
        self.toggle_button.setToolTip("Switch local or remote execution/viewer host")
        self.toggle_button.setStyleSheet(color_scheme.styles.generate_compact_button_style())
        self.toggle_button.clicked.connect(self.toggle)
        self.switcher = QtHostSwitcher(
            host_picker,
            color_scheme=color_scheme,
            parent=owner,
        )

    def install_header(self, header_parts: ManagerHeaderParts) -> None:
        self.toggle_button.setParent(header_parts.header)
        header_parts.title_layout.add_right_widget(self.toggle_button)

    def wrap_top_widget(self, content: QWidget) -> QWidget:
        container = QWidget(content.parentWidget())
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.switcher)
        layout.addWidget(content, 1)
        return container

    def toggle(self) -> None:
        if self.switcher.isHidden():
            self.switcher.show_switcher()
        else:
            self.switcher.hide_switcher()

    def cleanup(self) -> None:
        self.switcher.hide_switcher()


class _AskedPeerOutcomes(MroDispatch):
    """Nominal ``MroDispatch`` routing persisted profile offers vs peer refusals."""

    @handles(HoldingPeerProfile)
    def open_held(
        self,
        outcome: HoldingPeerProfile,
        host: QtHostPickerHost,
    ) -> Path:
        held_path: Path = outcome.path
        host.hide_active_switchers()
        host.open_held_profile(held_path)
        return held_path

    @handles(AskedPeerProfile)
    def present_refusal(
        self,
        outcome: AskedPeerProfile,
        host: QtHostPickerHost,
    ) -> HostConnectDecision:
        return host.present_connect_decision(host_connect_decision(outcome, host))


_ASKED_PEER_OUTCOMES = _AskedPeerOutcomes()
