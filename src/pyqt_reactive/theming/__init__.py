"""
Theming and styling system.

Color schemes, palette management, and stylesheet generation
for consistent application-wide theming.
"""

from pyqt_reactive.theming.accent_chrome import AccentChromeColors
from .color_scheme import ColorScheme
from .color_scheme_resolution import ColorSchemeResolution, WidgetTheme
from .palette_manager import PaletteManager, ThemeManager
from .style_generator import StatusColorRole, StyleSheetGenerator

__all__ = [
    "AccentChromeColors",
    "ColorScheme",
    "ColorSchemeResolution",
    "WidgetTheme",
    "PaletteManager",
    "ThemeManager",
    "StatusColorRole",
    "StyleSheetGenerator",
]
