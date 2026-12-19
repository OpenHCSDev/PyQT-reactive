"""Generic recursive Qt tree synchronization adapter."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem

from formbridge.services.tree_item_key import TreeItemKeyProviderABC


@dataclass
class TreeNode:
    """Generic tree node model for Qt tree widgets."""

    node_id: str
    node_type: str
    label: str
    status: str
    info: str
    children: list[TreeNode] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TreeNodeIdentity(TreeItemKeyProviderABC):
    """Stable typed identity stored in a Qt tree item."""

    node_type: str
    node_id: str

    def tree_item_key(self) -> str:
        return f"{self.node_type}:{self.node_id}"


class TreeSyncAdapter:
    """Sync typed node trees to QTreeWidgetItem hierarchies."""

    def sync_children(
        self,
        parent_item: QTreeWidgetItem,
        nodes: list[TreeNode],
    ) -> None:
        tree = parent_item.treeWidget()
        sorting_enabled = tree is not None and tree.isSortingEnabled()
        if tree is not None and sorting_enabled:
            tree.setSortingEnabled(False)
        try:
            children_by_identity: dict[TreeNodeIdentity, QTreeWidgetItem] = {}
            existing_identities: list[tuple[int, TreeNodeIdentity]] = []
            for index in range(parent_item.childCount()):
                child = parent_item.child(index)
                identity: object = child.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(identity, TreeNodeIdentity):
                    children_by_identity.setdefault(identity, child)
                    existing_identities.append((index, identity))

            seen: set[TreeNodeIdentity] = set()
            for node in nodes:
                identity = TreeNodeIdentity(node_type=node.node_type, node_id=node.node_id)
                seen.add(identity)
                child = children_by_identity.get(identity)
                if child is None:
                    child = QTreeWidgetItem([node.label, node.status, node.info])
                    child.setData(0, Qt.ItemDataRole.UserRole, identity)
                    parent_item.addChild(child)
                    children_by_identity[identity] = child
                else:
                    child.setText(0, node.label)
                    child.setText(1, node.status)
                    child.setText(2, node.info)

                self.sync_children(child, node.children)

            for index, identity in reversed(existing_identities):
                if identity not in seen:
                    parent_item.takeChild(index)
        finally:
            if tree is not None and sorting_enabled:
                tree.setSortingEnabled(True)
