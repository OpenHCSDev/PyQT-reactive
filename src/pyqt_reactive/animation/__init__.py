"""
Animation and visual effects system.

Game-engine inspired flash animation system with O(1) per-window
performance for visual feedback on value changes.
"""

from pyqt_reactive.animation.flash_config import FlashConfig, get_flash_config
from .flash_mixin import (
    FlashMixin,
    WindowFlashOverlay,
    OverlayGeometryCache,
    get_flash_color,
    get_flash_color_from_palette,
    FlashElement,
    create_list_item_element,
    get_widget_corner_radius,
    queue_visual_frame_callback,
    active_visual_frame_work_count,
)

def __getattr__(name: str):
    if name == "FlashOverlayOpenGL":
        try:
            from .flash_overlay_opengl import FlashOverlayOpenGL
        except ImportError:
            return None
        return FlashOverlayOpenGL
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "FlashConfig",
    "get_flash_config",
    "FlashMixin",
    "WindowFlashOverlay",
    "OverlayGeometryCache",
    "get_flash_color",
    "get_flash_color_from_palette",
    "FlashElement",
    "create_list_item_element",
    "FlashOverlayOpenGL",
    "get_widget_corner_radius",
    "queue_visual_frame_callback",
    "active_visual_frame_work_count",
]
