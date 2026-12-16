"""
Mixin for widgets that manage a ParameterFormManager with a scroll area.

Provides common functionality for scrolling to sections in the form.
Used by ConfigWindow and StepParameterEditorWidget.
"""
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtWidgets import QWidget

from pyqt_reactive.services.window_navigation import (
    FormFieldWindowNavigationDriver,
    NavigationWaitReason,
    RegisteredWindowNavigationReadiness,
    RegisteredWindowNavigationRequest,
)

if TYPE_CHECKING:
    from pyqt_reactive.widgets.structural_table import StructuralFlashTarget

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScrollTarget:
    """Resolved form navigation target."""

    field_name: str
    leaf_name: str
    section_path: str
    target_widget: QWidget
    groupbox_widget: Optional[QWidget]
    current_manager: Any
    is_field: bool
    structural_flash_target: Optional["StructuralFlashTarget"] = None


@dataclass(frozen=True)
class ScrollViewport:
    """Snapshot of scroll-area geometry used to compute navigation."""

    content_widget: QWidget
    viewport_height: int
    viewport_top: int
    viewport_bottom: int
    vertical_scroll_bar: Any


class ScrollableFormWindowNavigationDriver(FormFieldWindowNavigationDriver):
    """Field navigation driver that waits for scrollable-form layout readiness."""

    def __init__(self, owner: object) -> None:
        super().__init__(
            select_field=owner.select_and_scroll_to_field,
            form_manager=lambda: owner.form_manager,
        )
        self._owner = owner
        self.stable_geometry_sample_count = 2
        self._last_geometry_signature = None
        self._stable_geometry_samples = 0

    def readiness(
        self,
        request: RegisteredWindowNavigationRequest,
    ) -> RegisteredWindowNavigationReadiness:
        readiness = super().readiness(request)
        if not readiness.window_alive or readiness.needs_wait:
            return readiness
        if request.field_path is None:
            return readiness

        if self._owner.scroll_area is None:
            return RegisteredWindowNavigationReadiness(
                wait_reason=NavigationWaitReason.LAYOUT,
            )

        target, is_fallback = self._owner._resolve_navigation_scroll_target(
            request.field_path,
        )
        if target is None:
            return RegisteredWindowNavigationReadiness(
                wait_reason=NavigationWaitReason.FIELD_TARGET,
            )

        viewport = self._owner._scroll_viewport()
        if not self._target_geometry_is_stable(request, target, viewport):
            return RegisteredWindowNavigationReadiness(
                wait_reason=NavigationWaitReason.LAYOUT,
            )

        if (
            viewport.content_widget is None
            or viewport.viewport_height <= 0
            or viewport.vertical_scroll_bar.maximum() <= 0
        ):
            if self._owner._target_is_visible_for_navigation(
                target,
                viewport,
                is_fallback=is_fallback,
            ):
                return readiness
            return RegisteredWindowNavigationReadiness(
                wait_reason=NavigationWaitReason.LAYOUT,
            )

        if self._owner._target_is_visible_for_navigation(
            target,
            viewport,
            is_fallback=is_fallback,
        ):
            return readiness

        return readiness

    def _target_geometry_is_stable(
        self,
        request: RegisteredWindowNavigationRequest,
        target: ScrollTarget,
        viewport: ScrollViewport,
    ) -> bool:
        widget_top, widget_height, widget_bottom = self._owner._target_visual_bounds(
            target,
            viewport,
        )
        signature = (
            request.field_path,
            id(target.target_widget),
            id(self._owner._target_sizing_widget(target)),
            widget_top,
            widget_height,
            widget_bottom,
            viewport.viewport_height,
            viewport.vertical_scroll_bar.maximum(),
        )
        if signature != self._last_geometry_signature:
            self._last_geometry_signature = signature
            self._stable_geometry_samples = 1
            return False

        self._stable_geometry_samples += 1
        return self._stable_geometry_samples >= self.stable_geometry_sample_count

    def target_exposed(self, request: RegisteredWindowNavigationRequest) -> bool | None:
        if request.field_path is None:
            return None
        target, is_fallback = self._owner._resolve_navigation_scroll_target(request.field_path)
        # A contextual ancestor is not proof that the requested leaf is exposed.
        if target is None or is_fallback:
            return None
        viewport = self._owner._scroll_viewport()
        return (target.target_widget.isVisibleTo(self._owner.scroll_area.viewport())
                and self._owner._target_is_fully_visible(target, viewport))


