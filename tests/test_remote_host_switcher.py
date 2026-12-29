"""TOSEM Rung-5 verification for QtHostSwitcher, QtHostAddress, and nominal remediation."""

from __future__ import annotations

import os
from pathlib import Path

from formbridge.remote_host import (
    DiscoveryUnanswered,
    HeldHostRow,
    HostChoiceRow,
    LocalHostRow,
    PeersFoundAnswer,
)
from formbridge.services.zmq_server_info import BaseServerInfo
from formbridge.services.zmq_server_scan_service import (
    EndpointObservationSnapshot,
    ZMQServerScanService,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtWidgets import QTreeWidgetItem
from python_introspect.nominal import FieldCodec
from zmqruntime import TransportMode, ZMQConfig
from zmqruntime.messages import PongResponse, ServerRole
from zmqruntime.remote_access import (
    BearerSecret,
    DiscoveredPeer,
    GrantUnauthorized,
    HeldUiProfiles,
    HttpsEndpoint,
    OfferedPeerProfile,
    PeerHoldsService,
    PeerNode,
    PeerOffline,
    PeerRefusedProfile,
    ReachedRoute,
    RecordedIssue,
    ResolvedRoute,
    ServiceDaemonStopped,
    TailnetServeUnconfigured,
    UiConnectionProfile,
    UiCredential,
)

from pyqt_reactive.theming import ColorScheme
from pyqt_reactive.widgets.shared import (
    EnabledBrowserHostSwitching,
    QtHostAddress,
    QtHostPickerHost,
    QtHostSwitcher,
    QtProfilePastePanel,
    ZMQServerBrowserWidgetABC,
)


def _sample_profile(
    url: str = "https://gpu-rig.tail553874.ts.net:10000/mcp",
    *,
    address: str = "",
    grant_id: str = "grant-42",
    expires_at: float = 4_102_444_800.0,
) -> UiConnectionProfile:
    route = ReachedRoute(address=address) if address else ResolvedRoute()
    return UiConnectionProfile(
        endpoint=HttpsEndpoint.from_url_text(url),
        credential=UiCredential(
            grant_id=grant_id,
            namespace="openhcs",
            expires_at=expires_at,
            issued=RecordedIssue(issued_at=1_900_000_000.0),
            token=BearerSecret("tok_wave3b_secret"),
        ),
        route=route,
    )


class _RecordingPickerHost(QtHostPickerHost):
    def __init__(self, store_dir: Path) -> None:
        self._store = HeldUiProfiles(service_namespace="openhcs", state_root=store_dir)
        self.opened_choices: list[HostChoiceRow] = []
        self.opened_paths: list[Path] = []
        self.asked_addresses: list[str] = []
        self.discovery_requests: int = 0

    def profile_store(self) -> HeldUiProfiles:
        return self._store

    def open_host(self, choice: HostChoiceRow) -> None:
        self.opened_choices.append(choice)
        self.hide_active_switchers()

    def open_held_profile(self, path: Path) -> None:
        self.opened_paths.append(path)
        self.hide_active_switchers()

    def ask_peer_for_profile(self, found: DiscoveredPeer) -> None:
        self.asked_addresses.append(found.peer.address)

    def discover_hosts(self) -> None:
        self.discovery_requests += 1


class _HostAwareBrowser(QtHostPickerHost, ZMQServerBrowserWidgetABC):
    def __init__(self, store_dir: Path) -> None:
        self._store = HeldUiProfiles(service_namespace="openhcs", state_root=store_dir)
        self.opened_hosts: list[str] = []
        self.probed_peers: list[str] = []
        scan_service = ZMQServerScanService(
            config=ZMQConfig(),
            host="127.0.0.1",
            transport_mode=TransportMode.IPC,
            timeout_ms=50,
        )
        super().__init__(
            ports_to_scan=[7555],
            title="Pipeline Servers",
            color_scheme=ColorScheme(),
            scan_service=scan_service,
            host_picker=self,
        )

    def refresh_servers(self) -> None:
        return None

    def profile_store(self) -> HeldUiProfiles:
        return self._store

    def local_host_row(
        self,
        *,
        title: str = "This machine",
        unit_label: str = "live servers",
    ) -> LocalHostRow:
        return ZMQServerBrowserWidgetABC.local_host_row(
            self,
            title=title,
            unit_label=unit_label,
        )

    def open_host(self, choice: HostChoiceRow) -> None:
        if isinstance(choice, HeldHostRow):
            self.opened_hosts.append(choice.label())
            self.switch_scan_host(
                host="100.64.0.42",
                ports_to_scan=[18766],
                transport_mode=TransportMode.TCP,
            )
        else:
            self.opened_hosts.append(choice.label())
            self.switch_scan_host(
                host="127.0.0.1",
                ports_to_scan=[7555],
                transport_mode=TransportMode.IPC,
            )
        self.hide_active_switchers()

    def open_held_profile(self, path: Path) -> None:
        self.opened_hosts.append(str(path))
        self.hide_active_switchers()

    def ask_peer_for_profile(self, found: DiscoveredPeer) -> None:
        self.probed_peers.append(found.peer.address)

    def populate_tree(self, parsed_servers: list[BaseServerInfo]) -> None:
        for server in parsed_servers:
            self.server_tree.addTopLevelItem(
                QTreeWidgetItem([f"Port {server.port}", "Connected", server.server_name])
            )

    def on_browser_shown(self) -> None:
        return None

    def on_browser_hidden(self) -> None:
        return None

    def on_browser_cleanup(self) -> None:
        return None

    def periodic_domain_cleanup(self) -> None:
        return None

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        del item, column


def test_qt_host_switcher_lists_merges_forgets_and_submits_addresses(
    qapp,
    tmp_path: Path,
) -> None:
    del qapp
    host = _RecordingPickerHost(tmp_path / "state")
    saved_profile = _sample_profile(
        "https://lab-a100.tail553874.ts.net:10000/mcp",
        address="100.64.0.10",
    )
    held_path = host.profile_store().hold_for_peer("lab-a100", "100.64.0.10", saved_profile)
    if os.name != "nt":
        assert (held_path.stat().st_mode & 0o777) == 0o600

    switcher = QtHostSwitcher(host, color_scheme=ColorScheme())
    assert isinstance(switcher.address_input, QtHostAddress)
    assert isinstance(switcher.paste_panel, QtProfilePastePanel)

    switcher.show_switcher()
    assert not switcher.isHidden()
    assert host.discovery_requests == 1
    assert len(switcher.listed_rows()) == 2
    assert switcher.listed_rows()[0].label() == "This machine"
    assert "lab-a100" in switcher.listed_rows()[1].label()

    peer_match = PeerHoldsService(
        peer=PeerNode(name="lab-a100", address="100.64.0.10", online=True),
        unit_count=3,
        unit_label="pipelines",
    )
    peer_new = PeerHoldsService(
        peer=PeerNode(name="microscope-node", address="100.64.0.99", online=True),
        unit_count=1,
        unit_label="viewers",
    )
    peer_offline = PeerOffline(
        peer=PeerNode(name="laptop-off", address="100.64.0.77", online=False)
    )
    host.found_peers = (peer_match, peer_new, peer_offline)
    host.discovery_answered(PeersFoundAnswer(found=host.found_peers))

    rows = switcher.listed_rows()
    assert len(rows) == 3
    assert rows[1].label() == "lab-a100 · 3 pipelines"
    assert "2 found" in switcher.prompt_label.text()

    # Clicking discovered peer triggers ask_peer_for_profile without dismissing
    switcher.activate_row_at(2)
    assert host.asked_addresses == ["100.64.0.99"]
    assert not switcher.isHidden()

    # Manual address entry submits and clears input
    switcher.address_input.setText("researcher@cluster.internal:2222")
    switcher.address_input.returnPressed.emit()
    assert switcher.address_input.text() == ""
    assert host.asked_addresses[-1] == "cluster.internal"

    # Column-1 Forget action unlinks 0o600 profile and relists as DiscoveredPeerHostRow
    held_item = switcher.host_tree.topLevelItem(1)
    assert held_item is not None
    assert held_item.text(1) == "Forget this host"
    switcher.host_tree.itemClicked.emit(held_item, 1)
    assert not held_path.exists()
    assert len(switcher.listed_rows()) == 3
    updated_item = switcher.host_tree.topLevelItem(1)
    assert updated_item is not None
    assert updated_item.text(1) == ""

    # Discovery failure keeps rows intact and updates prompt
    host.discovery_answered(DiscoveryUnanswered(reason="tailscale offline"))
    assert "tailscale offline" in switcher.prompt_label.text()

    # Escape hides switcher and deregisters it
    esc = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_Escape,
        Qt.KeyboardModifier.NoModifier,
    )
    switcher.keyPressEvent(esc)
    assert switcher.isHidden()


def test_qt_host_switcher_remediation_clipboard_offer_and_inline_profile_paste(
    qapp,
    tmp_path: Path,
) -> None:
    del qapp
    host = _RecordingPickerHost(tmp_path / "state")
    switcher = QtHostSwitcher(host, color_scheme=ColorScheme())
    switcher.show_switcher()

    peer_dgx = PeerHoldsService(
        peer=PeerNode(name="dgx-station", address="100.64.1.5", online=True),
        unit_count=2,
        unit_label="runs",
    )
    asked_refusal = PeerRefusedProfile(
        found=peer_dgx,
        reason=GrantUnauthorized(
            grant_command="openhcs grant-ui --peer laptop",
            detail="funnel",
        ),
    )
    outcome = host.present_asked_peer(asked_refusal)
    assert not isinstance(outcome, Path)
    assert not switcher.remediation_frame.isHidden()
    assert "dgx-station" in switcher.remediation_summary_label.text()

    buttons = switcher.remediation_buttons()
    assert len(buttons) == 2

    # 1. Copy command button writes exact remediation command to QGuiApplication clipboard
    buttons[0].click()
    assert QGuiApplication.clipboard().text() == "openhcs grant-ui --peer laptop"

    # Also verify TailnetServeUnconfigured & ServiceDaemonStopped render cleanly
    for alt_reason in (
        TailnetServeUnconfigured(local_port=8766, suggested_https_port=10000),
        ServiceDaemonStopped(service_name="openhcs", start_command="openhcs serve"),
    ):
        alt_outcome = host.present_asked_peer(PeerRefusedProfile(found=peer_dgx, reason=alt_reason))
        assert not isinstance(alt_outcome, Path)
        assert len(switcher.remediation_buttons()) == 2

    # 2. Paste profile button opens inline QFrame paste panel (zero modal QDialog)
    paste_btn = switcher.remediation_buttons()[1]
    paste_btn.click()
    assert not switcher.paste_panel.isHidden()

    # Reject malformed JSON without writing files
    switcher.paste_panel.set_editor_text("{not-valid-json")
    switcher.paste_panel.submit_paste()
    assert switcher.paste_panel.isHidden()
    assert host.opened_paths == []
    assert "Could not hold that profile" in switcher.prompt_label.text()

    # Re-open paste panel and submit valid UiConnectionProfile JSON
    paste_btn.click()
    valid_profile = _sample_profile(
        "https://dgx-station.tail553874.ts.net:10000/mcp",
        address="100.64.1.5",
        grant_id="grant-dgx",
    )
    encoded = FieldCodec.compact(FieldCodec.encode(valid_profile, UiConnectionProfile))
    switcher.paste_panel.set_editor_text(encoded)
    switcher.paste_panel.submit_paste()

    assert len(host.opened_paths) == 1
    saved_file = host.opened_paths[0]
    assert saved_file.is_file()
    if os.name != "nt":
        assert (saved_file.stat().st_mode & 0o777) == 0o600
    assert switcher.isHidden()

    # 3. Direct OfferedPeerProfile persists 0o600 and opens via _AskedPeerOutcomes MroDispatch
    switcher.show_switcher()
    offered_profile = _sample_profile(
        "https://vast-node.tail553874.ts.net:10000/mcp",
        address="100.64.1.9",
        grant_id="grant-vast",
    )
    offered_path = host.present_asked_peer(
        OfferedPeerProfile(
            found=PeerHoldsService(
                peer=PeerNode(name="vast-node", address="100.64.1.9", online=True),
                unit_count=1,
                unit_label="runs",
            ),
            profile=offered_profile,
        )
    )
    assert isinstance(offered_path, Path)
    assert offered_path.is_file()
    if os.name != "nt":
        assert (offered_path.stat().st_mode & 0o777) == 0o600
    assert switcher.isHidden()


def test_zmq_server_browser_integrates_cooperative_qt_host_switcher(
    qapp,
    tmp_path: Path,
) -> None:
    del qapp
    browser = _HostAwareBrowser(tmp_path / "browser-state")
    try:
        assert isinstance(browser.host_switching, EnabledBrowserHostSwitching)
        assert browser.host_switching.switcher.isHidden()

        # Commit one live local server heartbeat and verify LocalHostRow projection
        pong = PongResponse(
            port=7555,
            control_port=8555,
            ready=True,
            server="OpenHCSExecutionServer",
            server_role=ServerRole.EXECUTION,
        )
        browser._commit_endpoint_snapshot(EndpointObservationSnapshot.from_responses([pong]))
        assert browser.local_host_row().label() == "This machine · 1 live servers"

        # Hold a remote profile and open the inline host switcher from the header button
        held_profile = _sample_profile(
            "https://remote-microscope.tail553874.ts.net:10000/mcp",
            address="100.64.0.42",
        )
        browser.profile_store().hold_for_peer(
            "remote-microscope",
            "100.64.0.42",
            held_profile,
        )

        browser.host_switching.toggle_button.click()
        assert not browser.host_switching.switcher.isHidden()
        rows = browser.host_switching.switcher.listed_rows()
        assert len(rows) == 2
        assert rows[0].label() == "This machine · 1 live servers"

        # Selecting remote held host retargets ZMQServerScanService onto TCP remote host
        browser.host_switching.switcher.activate_row_at(1)
        assert len(browser.opened_hosts) == 1
        assert browser._scan_service.host == "100.64.0.42"
        assert browser._scan_service.transport_mode == TransportMode.TCP
        assert browser._scan_ports == (18766,)
        assert browser.host_switching.switcher.isHidden()
    finally:
        browser.cleanup()
