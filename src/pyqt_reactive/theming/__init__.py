"""
Theming and styling system.

Color schemes, palette management, and stylesheet generation
for consistent application-wide theming.
"""

from pyqt_reactive.theming.accent_chrome import AccentChromeColors
from pyqt_reactive.theming.color_scheme import ColorScheme
from pyqt_reactive.theming.color_scheme_resolution import WidgetTheme
from pyqt_reactive.theming.palette_manager import PaletteManager, ThemeManager
from pyqt_reactive.theming.style_generator import StatusColorRole, StyleSheetGenerator

__all__ = [
    "AccentChromeColors",
    "ColorScheme",
    "WidgetTheme",
    "PaletteManager",
    "ThemeManager",
    "StatusColorRole",
    "StyleSheetGenerator",
]
