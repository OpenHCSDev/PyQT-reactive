"""Dirty-state presentation for ObjectState-backed form windows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from objectstate import ObjectState


@dataclass(frozen=True, slots=True)
class DirtyWindowPresentation:
    """Presentation state for a form window's dirty/signature-diff markers."""

    window_title: str
    header_text: str
    save_label: str
    is_dirty: bool
    has_signature_diff: bool
    mark_save_label_dirty: bool = True


@dataclass(slots=True)
class DirtyWindowStateTracker:
    """Track ObjectState dirty status for managed form windows."""

    state_provider: Callable[[], "ObjectState | None"]
    change_emitter: Callable[[bool], None]
    has_changes: bool = False

    @property
    def is_dirty(self) -> bool:
        state = self.state_provider()
        if state is None:
            return False
        return bool(state.is_raw_dirty)

    @property
    def has_signature_diff(self) -> bool:
        state = self.state_provider()
        if state is None:
            return False
        return bool(state.signature_diff_fields)

    def detect_changes(self) -> bool:
        has_changes = self.is_dirty
        if has_changes != self.has_changes:
            self.has_changes = has_changes
            self.change_emitter(has_changes)
        return has_changes
