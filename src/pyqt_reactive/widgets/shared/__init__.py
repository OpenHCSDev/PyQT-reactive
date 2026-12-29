"""
Shared widget utilities and components.
"""

from __future__ import annotations

import importlib

_EXPORTS = {
    "ScrollableFormMixin": (
        "pyqt_reactive.widgets.shared.scrollable_form_mixin",
        "ScrollableFormMixin",
    ),
    "TabbedFormWidget": (
        "pyqt_reactive.widgets.shared.config_action_tabs",
        "TabbedFormWidget",
    ),
    "TabConfig": (
        "pyqt_reactive.widgets.shared.config_action_tabs",
        "TabConfig",
    ),
    "TabbedFormConfig": (
        "pyqt_reactive.widgets.shared.config_action_tabs",
        "TabbedFormConfig",
    ),
    "ActionTabSpec": (
        "pyqt_reactive.widgets.shared.action_tabbed_window_body",
        "ActionTabSpec",
    ),
    "ActionTabMaterialization": (
        "pyqt_reactive.widgets.shared.action_tabbed_window_body",
        "ActionTabMaterialization",
    ),
    "ActionTabbedWindowBody": (
        "pyqt_reactive.widgets.shared.action_tabbed_window_body",
        "ActionTabbedWindowBody",
    ),
    "BaseManagedWindow": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "BaseManagedWindow",
    ),
    "ManagedStateRestorePolicy": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "ManagedStateRestorePolicy",
    ),
    "ManagedWindowActionCapabilities": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "ManagedWindowActionCapabilities",
    ),
    "ManagedWindowAction": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "ManagedWindowAction",
    ),
    "DirtyWindowPresentation": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "DirtyWindowPresentation",
    ),
    "DirtyWindowStateTracker": (
        "pyqt_reactive.widgets.shared.base_form_dialog",
        "DirtyWindowStateTracker",
    ),
    "DetachableActionBar": (
        "pyqt_reactive.widgets.shared.detachable_action_bar",
        "DetachableActionBar",
    ),
    "DetachableActionBarHost": (
        "pyqt_reactive.widgets.shared.detachable_action_bar",
        "DetachableActionBarHost",
    ),
    "FormWindowActionHeader": (
        "pyqt_reactive.widgets.shared.form_window_action_header",
        "FormWindowActionHeader",
    ),
    "ScrollableFormBodyParts": (
        "pyqt_reactive.widgets.shared.scrollable_form_body",
        "ScrollableFormBodyParts",
    ),
    "create_scrollable_form_body": (
        "pyqt_reactive.widgets.shared.scrollable_form_body",
        "create_scrollable_form_body",
    ),
    "HeaderAction": (
        "pyqt_reactive.widgets.shared.form_window_action_header",
        "HeaderAction",
    ),
    "HeaderActionGroup": (
        "pyqt_reactive.widgets.shared.form_window_action_header",
        "HeaderActionGroup",
    ),
    "TearOffTabWidget": (
        "pyqt_reactive.widgets.shared.tear_off_tab_widget",
        "TearOffTabWidget",
    ),
    "FloatingTabWindow": (
        "pyqt_reactive.widgets.shared.tear_off_tab_widget",
        "FloatingTabWindow",
    ),
    "TearOffTabBar": (
        "pyqt_reactive.widgets.shared.tear_off_tab_widget",
        "TearOffTabBar",
    ),
    "TearOffRegistry": (
        "pyqt_reactive.widgets.shared.tear_off_tab_widget",
        "TearOffRegistry",
    ),
    "ResponsiveTwoRowWidget": (
        "pyqt_reactive.widgets.shared.responsive_layout_widgets",
        "ResponsiveTwoRowWidget",
    ),
    "ResponsiveParameterRow": (
        "pyqt_reactive.widgets.shared.responsive_layout_widgets",
        "ResponsiveParameterRow",
    ),
    "StagedWrapLayout": (
        "pyqt_reactive.widgets.shared.responsive_layout_widgets",
        "StagedWrapLayout",
    ),
    "ResponsiveGroupBoxTitle": (
        "pyqt_reactive.widgets.shared.responsive_groupbox_title",
        "ResponsiveGroupBoxTitle",
    ),
    "TreeNode": (
        "pyqt_reactive.widgets.shared.tree_sync_adapter",
        "TreeNode",
    ),
    "TreeNodeIdentity": (
        "pyqt_reactive.widgets.shared.tree_sync_adapter",
        "TreeNodeIdentity",
    ),
    "TreeSyncAdapter": (
        "pyqt_reactive.widgets.shared.tree_sync_adapter",
        "TreeSyncAdapter",
    ),
    "TreeItemKeyBuilderABC": (
        "pyqt_reactive.widgets.shared.zmq_server_browser_widget",
        "TreeItemKeyBuilderABC",
    ),
    "TypedPayloadTreeItemKeyBuilder": (
        "pyqt_reactive.widgets.shared.zmq_server_browser_widget",
        "TypedPayloadTreeItemKeyBuilder",
    ),
    "TreeStateAdapter": (
        "pyqt_reactive.widgets.shared.zmq_server_browser_widget",
        "TreeStateAdapter",
    ),
    "TreeRebuildCoordinator": (
        "pyqt_reactive.widgets.shared.zmq_server_browser_widget",
        "TreeRebuildCoordinator",
    ),
    "ScopedTableWidget": (
        "pyqt_reactive.widgets.shared.scoped_table_widget",
        "ScopedTableWidget",
    ),
    "ManagerHeaderParts": (
        "pyqt_reactive.widgets.shared.manager_ui_scaffold",
        "ManagerHeaderParts",
    ),
    "create_manager_header": (
        "pyqt_reactive.widgets.shared.manager_ui_scaffold",
        "create_manager_header",
    ),
    "setup_vertical_manager_layout": (
        "pyqt_reactive.widgets.shared.manager_ui_scaffold",
        "setup_vertical_manager_layout",
    ),
    "ZMQServerBrowserWidgetABC": (
        "pyqt_reactive.widgets.shared.zmq_server_browser_widget",
        "ZMQServerBrowserWidgetABC",
    ),
    "BrowserHostSwitching": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "BrowserHostSwitching",
    ),
    "DisabledBrowserHostSwitching": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "DisabledBrowserHostSwitching",
    ),
    "EnabledBrowserHostSwitching": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "EnabledBrowserHostSwitching",
    ),
    "QtHostAddress": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "QtHostAddress",
    ),
    "QtProfilePastePanel": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "QtProfilePastePanel",
    ),
    "QtHostPickerHost": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "QtHostPickerHost",
    ),
    "QtHostSwitcher": (
        "pyqt_reactive.widgets.shared.remote_host_switcher",
        "QtHostSwitcher",
    ),
}

__all__ = [
    *_EXPORTS,
]


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    module_name, attr_name = _EXPORTS[name]
    module = importlib.import_module(module_name)
    module_attributes = vars(module)
    if attr_name not in module_attributes:
        raise AttributeError(f"module {module_name!r} has no exported attribute {attr_name!r}")
    value = module_attributes[attr_name]
    globals()[name] = value
    return value
