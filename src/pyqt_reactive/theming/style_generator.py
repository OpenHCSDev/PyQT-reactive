"""
QStyleSheet Generator for OpenHCS PySide6 GUI

Generates dynamic QStyleSheet strings from ColorScheme objects, enabling
centralized styling with theme support. Replaces hardcoded color strings with
semantic color scheme references.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtGui import QColor

from formbridge.forms import layout_constants

from pyqt_reactive.theming.accent_chrome import AccentChromeColors
from pyqt_reactive.theming.color_scheme import ColorScheme

logger = logging.getLogger(__name__)


class StatusColorRole(Enum):
    """Closed status color roles supported by the theme."""

    def __new__(
        cls,
        value: str,
        color_resolver: Callable[[ColorScheme], tuple[int, int, int]],
    ) -> "StatusColorRole":
        member = object.__new__(cls)
        member._value_ = value
        member._color_resolver = color_resolver
        return member

    SUCCESS = ("success", lambda color_scheme: color_scheme.status_success)
    WARNING = ("warning", lambda color_scheme: color_scheme.status_warning)
    ERROR = ("error", lambda color_scheme: color_scheme.status_error)
    INFO = ("info", lambda color_scheme: color_scheme.status_info)
    UNKNOWN = ("unknown", lambda color_scheme: color_scheme.text_secondary)

    def color_hex(self, color_scheme: ColorScheme) -> str:
        """Resolve this role through its member-owned color selection leaf."""

        return color_scheme.to_hex(self._color_resolver(color_scheme))


@dataclass(frozen=True, slots=True)
class PushButtonStyleSpec:
    """Visual token spec for a themed QPushButton stylesheet."""

    bg: str | None = None
    text: str | None = None
    hover: str | None = None
    border: str = "none"
    border_radius: int | None = None
    padding: str | None = None
    font_size: str | None = None
    font_weight: str | None = None
    pressed: str | None = None
    include_disabled: bool = False
    disabled_border: str | None = None

    def render(self, color_scheme: ColorScheme) -> str:
        """Render this button spec against ``color_scheme``."""
        layout = layout_constants.CURRENT_LAYOUT
        bg_val = color_scheme.to_hex(color_scheme.button_normal_bg) if self.bg is None else self.bg
        text_val = color_scheme.to_hex(color_scheme.button_text) if self.text is None else self.text
        hover_val = color_scheme.to_hex(color_scheme.button_hover_bg) if self.hover is None else self.hover
        radius = layout.widget_corner_radius if self.border_radius is None else self.border_radius
        pad = f"{layout.widget_padding}px" if self.padding is None else self.padding
        extras = ""
        if self.font_size:
            extras += f"\n                font-size: {self.font_size};"
        if self.font_weight:
            extras += f"\n                font-weight: {self.font_weight};"
        parts = [
            f"""
            QPushButton {{
                background-color: {bg_val};
                color: {text_val};
                border: {self.border};
                border-radius: {radius}px;
                padding: {pad};{extras}
            }}
            QPushButton:hover {{
                background-color: {hover_val};
            }}"""
        ]
        if self.pressed is not None:
            parts.append(
                f"""
            QPushButton:pressed {{
                background-color: {self.pressed};
            }}"""
            )
        if self.include_disabled:
            border_line = f"\n                border: {self.disabled_border};" if self.disabled_border else ""
            parts.append(
                f"""
            QPushButton:disabled {{
                background-color: {color_scheme.to_hex(color_scheme.button_disabled_bg)};
                color: {color_scheme.to_hex(color_scheme.button_disabled_text)};{border_line}
            }}"""
            )
        return "".join(parts)


class StyleSheetGenerator:
    """
    Generates QStyleSheet strings from ColorScheme objects.
    
    Provides methods to generate complete stylesheets for different widget types,
    replacing hardcoded colors with centralized color scheme references.
    """
    
    def __init__(self, color_scheme: ColorScheme):
        """
        Initialize the style generator with a color scheme.
        
        Args:
            color_scheme: ColorScheme instance to use for styling
        """
        self.color_scheme = color_scheme
    
    def update_color_scheme(self, color_scheme: ColorScheme):
        """
        Update the color scheme used for style generation.
        
        Args:
            color_scheme: New ColorScheme instance
        """
        self.color_scheme = color_scheme
    
    def generate_dialog_style(self) -> str:
        """
        Generate QStyleSheet for dialog windows.
        
        Returns:
            str: Complete QStyleSheet for dialog styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            QDialog {{
                background-color: {cs.to_hex(cs.window_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QGroupBox {{
                font-weight: bold;
                border: none;
                border-radius: {layout.dialog_groupbox_corner_radius}px;
                margin-top: 5px;
                padding-top: 5px;
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: {cs.to_hex(cs.text_accent)};
            }}
            QLabel {{
                color: {cs.to_hex(cs.text_secondary)};
            }}
            QCheckBox {{
                color: {cs.to_hex(cs.text_primary)};
            }}
        """ + self.generate_text_input_style()

    def generate_text_input_style(self) -> str:
        """Every field a user types into, one line or many: the input colours, a border,
        and the focus border while it has focus. A dialog applies it to its fields; a
        window applies it to a composer or editor it owns."""

        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        fields = ("QLineEdit", "QPlainTextEdit", "QTextEdit", "QSpinBox", "QDoubleSpinBox", "QComboBox")
        return f"""
            {", ".join(fields)} {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.input_text)};
                border: 1px solid {cs.to_hex(cs.input_border)};
                border-radius: {layout.widget_corner_radius}px;
                padding: 5px;
            }}
            {", ".join(f"{field}:focus" for field in fields)} {{
                border: 1px solid {cs.to_hex(cs.input_focus_border)};
            }}
        """

    def generate_menu_style(self) -> str:
        """Generate application-wide menu bar and popup menu styling."""
        cs = self.color_scheme
        return f"""
            QMenuBar {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QMenuBar::item {{
                background-color: transparent;
            }}
            QMenuBar::item:selected, QMenuBar::item:pressed {{
                background-color: {cs.to_hex(cs.button_hover_bg)};
            }}
            QMenu {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QMenu::item:selected {{
                background-color: {cs.to_hex(cs.button_hover_bg)};
            }}
            QMenu::separator {{
                background-color: {cs.to_hex(cs.separator_color)};
            }}
        """

    def generate_scrollbar_style(self) -> str:
        """Generate application-wide styling for both scrollbar orientations."""
        cs = self.color_scheme
        return f"""
            QScrollBar:vertical, QScrollBar:horizontal {{
                background-color: {cs.to_hex(cs.panel_bg)};
            }}
            QScrollBar::handle:vertical {{
                background-color: {cs.to_hex(cs.button_normal_bg)};
            }}
            QScrollBar::handle:horizontal {{
                background-color: {cs.to_hex(cs.button_normal_bg)};
            }}
            QScrollBar::handle:vertical:hover,
            QScrollBar::handle:horizontal:hover {{
                background-color: {cs.to_hex(cs.button_hover_bg)};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
                background-color: {cs.to_hex(cs.panel_bg)};
            }}
        """

    def generate_native_control_style(self) -> str:
        """Style OS-painted chrome without changing form-widget geometry."""

        return (
            self.generate_dialog_color_style()
            + "\n"
            + self.generate_menu_style()
            + "\n"
            + self.generate_scrollbar_style()
            + "\n"
            + self.generate_tab_color_style()
            + "\n"
            + self.generate_splitter_style()
        )

    def generate_splitter_style(self) -> str:
        """Keep native splitter geometry while making its handle visible."""

        cs = self.color_scheme
        return f"""
            QSplitter::handle {{
                background-color: {cs.to_hex(cs.border_color)};
            }}
            QSplitter::handle:hover {{
                background-color: {cs.to_hex(cs.border_light)};
            }}
        """

    def generate_application_control_style(self) -> str:
        """Style application controls without restyling form containers."""

        return (
            self.generate_native_control_style()
            + "\n"
            + self.generate_native_form_control_color_style()
            + "\n"
            + self.generate_button_style()
        )

    def _combobox_dropdown_qss(self) -> str:
        cs = self.color_scheme
        return f"""
            QComboBox QAbstractItemView {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.input_text)};
                selection-background-color: {cs.to_hex(cs.selection_bg)};
                selection-color: {cs.to_hex(cs.selection_text)};
            }}"""

    def generate_native_form_control_color_style(self) -> str:
        """Color OS-sensitive form controls without changing their geometry."""

        cs = self.color_scheme
        return f"""
            QToolTip {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
                border: 1px solid {cs.to_hex(cs.border_color)};
            }}
            QComboBox {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.input_text)};
            }}{self._combobox_dropdown_qss()}
            QProgressBar {{
                background-color: {cs.to_hex(cs.progress_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QProgressBar::chunk {{
                background-color: {cs.to_hex(cs.progress_fill)};
            }}
            QCheckBox {{
                color: {cs.to_hex(cs.text_primary)};
            }}
        """

    def generate_tree_widget_style(self) -> str:
        """
        Generate QStyleSheet for tree widgets and list widgets.

        Returns:
            str: Complete QStyleSheet for tree/list widget styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            QTreeWidget, QListWidget {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
                alternate-background-color: {cs.to_hex(cs.alternate_row_bg)};
                border: none;
                border-radius: {layout.widget_corner_radius}px;
                selection-background-color: {cs.to_hex(cs.selection_bg)};
            }}
            QTreeWidget::item, QListWidget::item {{
                padding: 2px 4px;
                border-bottom: none;
                background-color: transparent;
            }}
            QTreeWidget::item:hover {{
                background-color: {cs.to_hex(cs.hover_bg)};
            }}
            QTreeWidget::item:selected {{
                background-color: {cs.to_hex(cs.selection_bg)};
                color: {cs.to_hex(cs.selection_text)};
            }}
            QListWidget::item:hover, QListWidget::item:selected {{
                background-color: transparent;
            }}
            QHeaderView::section {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
                padding: 4px;
                border: none;
                border-bottom: 1px solid {cs.to_hex(cs.border_color)};
                font-weight: normal;
            }}
        """

    def generate_list_widget_style(self) -> str:
        """Alias for generate_tree_widget_style (includes QListWidget styling)."""
        return self.generate_tree_widget_style()

    def generate_table_widget_style(self) -> str:
        """
        Generate QStyleSheet for table widgets.

        Returns:
            str: Complete QStyleSheet for table widget styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            QTableWidget {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
                border: none;
                border-radius: {layout.widget_corner_radius}px;
                gridline-color: {cs.to_hex(cs.border_color)};
                selection-background-color: {cs.to_hex(cs.selection_bg)};
            }}
            QTableWidget::item {{
                padding: 4px;
                border: none;
                qproperty-wordWrap: false;
            }}
            QTableWidget::item:hover {{
                background-color: {cs.to_hex(cs.hover_bg)};
            }}
            QTableWidget::item:selected {{
                background-color: {cs.to_hex(cs.selection_bg)};
                color: {cs.to_hex(cs.selection_text)};
            }}
            QHeaderView::section {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.text_primary)};
                padding: 5px;
                border: none;
                border-bottom: 1px solid {cs.to_hex(cs.border_color)};
                font-weight: bold;
            }}
        """
    
    def generate_push_button_style(self, spec: PushButtonStyleSpec) -> str:
        """Generate a themed QPushButton stylesheet from a PushButtonStyleSpec."""
        return spec.render(self.color_scheme)

    def generate_compact_button_style(self) -> str:
        """Generate QStyleSheet for compact title/reset buttons."""
        return PushButtonStyleSpec(
            border_radius=3,
            padding="2px 6px",
            font_size="11px",
            pressed=self.color_scheme.to_hex(self.color_scheme.button_pressed_bg),
        ).render(self.color_scheme)

    def generate_dialog_close_button_style(self) -> str:
        """Generate QStyleSheet for dialog close buttons."""
        return PushButtonStyleSpec(
            border_radius=3,
            padding="6px 12px",
            font_weight="normal",
            pressed=self.color_scheme.to_hex(self.color_scheme.button_pressed_bg),
        ).render(self.color_scheme)

    def generate_button_style(self) -> str:
        """Generate QStyleSheet for buttons with all states."""
        cs = self.color_scheme
        return PushButtonStyleSpec(
            pressed=cs.to_hex(cs.button_pressed_bg),
            include_disabled=True,
        ).render(cs)

    def _input_box_qss(self, selector: str, *, border: str, padding: str) -> str:
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            {selector} {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.input_text)};
                border: {border};
                border-radius: {layout.widget_corner_radius}px;
                padding: {padding};
            }}"""

    def generate_combobox_style(self) -> str:
        """Generate QStyleSheet for combo boxes with dropdown styling."""
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return (
            self._input_box_qss(
                "QComboBox",
                border=f"1px solid {cs.to_hex(cs.input_border)}",
                padding=f"{layout.widget_padding}px",
            )
            + self._combobox_dropdown_qss()
        )
    
    def generate_progress_bar_style(self) -> str:
        """
        Generate QStyleSheet for progress bars.
        
        Returns:
            str: Complete QStyleSheet for progress bar styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            QProgressBar {{
                border: none;
                border-radius: {layout.widget_corner_radius}px;
                background-color: {cs.to_hex(cs.progress_bg)};
                color: {cs.to_hex(cs.text_primary)};
                text-align: center;
            }}
            QProgressBar::chunk {{
                background-color: {cs.to_hex(cs.progress_fill)};
                border-radius: {layout.progress_chunk_corner_radius}px;
            }}
        """
    
    def generate_frame_style(self) -> str:
        """
        Generate QStyleSheet for frames and panels.

        Returns:
            str: Complete QStyleSheet for frame styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return f"""
            QFrame {{
                background-color: {cs.to_hex(cs.frame_bg)};
                border: none;
                border-radius: {layout.widget_corner_radius}px;
                padding: {layout.widget_padding}px;
            }}
        """

    def generate_tab_color_style(self) -> str:
        """Color native tab controls without changing their layout geometry."""

        cs = self.color_scheme
        return f"""
            QTabWidget::pane {{
                background-color: {cs.to_hex(cs.panel_bg)};
            }}
            QTabBar {{
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QTabBar::tab {{
                background-color: {cs.to_hex(cs.tab_bg)};
                color: {cs.to_hex(cs.text_secondary)};
            }}
            QTabBar::tab:selected {{
                background-color: {cs.to_hex(cs.selected_tab_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QTabBar::tab:hover {{
                background-color: {cs.to_hex(cs.button_hover_bg)};
            }}
        """

    def generate_action_tab_bar_style(self, accent_color: QColor | None = None) -> str:
        """Generate QTabBar QSS for ActionTabbedWindowBody (default or scope-accented)."""
        cs = self.color_scheme
        height = layout_constants.CURRENT_LAYOUT.button_height
        if accent_color is not None:
            border = "none"
            selected = f"background-color: {accent_color.name()}; color: white;"
            hover_sel = "QTabBar::tab:hover:!selected"
            hover = f"background-color: {accent_color.lighter(115).name()}; color: white;"
        else:
            border = f"1px solid {cs.to_hex(cs.text_primary)}"
            selected = f"background-color: {cs.to_hex(cs.selection_bg)};"
            hover_sel = "QTabBar::tab:hover"
            hover = f"background-color: {cs.to_hex(cs.button_hover_bg)};"
        return f"""
            QTabBar::tab {{
                background-color: {cs.to_hex(cs.input_bg)};
                color: {cs.to_hex(cs.text_primary)};
                padding: 0px 16px;
                margin-right: 2px;
                border: {border};
                border-radius: 4px 4px 0 0;
                height: {height}px;
            }}
            QTabBar::tab:selected {{ {selected} }}
            {hover_sel} {{ {hover} }}
        """

    def generate_dialog_color_style(self) -> str:
        """Color every Qt dialog without imposing per-dialog layout rules."""

        cs = self.color_scheme
        return f"""
            QDialog, QMessageBox, QFileDialog {{
                background-color: {cs.to_hex(cs.window_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QDialog QLabel, QMessageBox QLabel, QFileDialog QLabel {{
                color: {cs.to_hex(cs.text_primary)};
            }}
        """

    def generate_tab_widget_style(self) -> str:
        """
        Generate QStyleSheet for tab widgets.

        Returns:
            str: Complete QStyleSheet for tab widget styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        return self.generate_tab_color_style() + f"""
            QTabWidget::pane {{
                border: 1px solid {cs.to_hex(cs.border_color)};
                border-radius: {layout.widget_corner_radius}px;
            }}
            QTabBar::tab {{
                border: none;
                border-top-left-radius: {layout.widget_corner_radius}px;
                border-top-right-radius: {layout.widget_corner_radius}px;
                padding: 8px 16px;
                margin-right: 2px;
            }}
            QTabBar::tab:selected {{
                font-weight: bold;
                border-bottom: 2px solid {cs.to_hex(cs.text_accent)};
            }}
        """
    
    def generate_system_monitor_style(self) -> str:
        """
        Generate QStyleSheet for system monitor widget.

        Returns:
            str: Complete QStyleSheet for system monitor styling
        """
        cs = self.color_scheme
        return f"""
            SystemMonitorWidget {{
                background-color: {cs.to_hex(cs.window_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QLabel {{
                color: {cs.to_hex(cs.text_primary)};
            }}
            #header_label {{
                color: {cs.to_hex(cs.text_accent)};
                font-weight: bold;
                font-size: 14px;
            }}
            #info_panel {{
                background-color: {cs.to_hex(cs.panel_bg)};
            }}
            #info_title {{
                color: {cs.to_hex(cs.text_accent)};
                font-weight: bold;
                font-size: 11px;
            }}
            #info_label_key {{
                color: {cs.to_hex(cs.text_secondary)};
                font-size: 10px;
            }}
            #info_label_value {{
                color: {cs.to_hex(cs.text_primary)};
                font-weight: bold;
                font-size: 11px;
            }}
        """
    
    def generate_complete_application_style(self) -> str:
        """
        Generate complete application-wide QStyleSheet.
        
        Returns:
            str: Complete QStyleSheet for entire application
        """
        return (
            self.generate_dialog_style() + "\n" +
            self.generate_application_control_style() + "\n" +
            self.generate_tree_widget_style() + "\n" +
            self.generate_combobox_style() + "\n" +
            self.generate_progress_bar_style() + "\n" +
            self.generate_frame_style() + "\n" +
            self.generate_system_monitor_style()
        )
    
    def generate_config_window_style(self) -> str:
        """
        Generate QStyleSheet for configuration windows with button panel.

        Returns:
            str: Complete QStyleSheet for config window styling
        """
        cs = self.color_scheme
        layout = layout_constants.CURRENT_LAYOUT
        widget_padding = layout.widget_padding
        groupbox_margin_top = layout.groupbox_margin_top
        groupbox_padding_top = layout.groupbox_padding_top

        return f"""
            QDialog {{
                background-color: {cs.to_hex(cs.window_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QGroupBox {{
                font-weight: bold;
                border: none;
                border-radius: {layout.groupbox_corner_radius}px;
                margin-top: {groupbox_margin_top}px;
                padding-top: {groupbox_padding_top}px;
                background-color: {cs.to_hex(cs.panel_bg)};
                color: {cs.to_hex(cs.text_primary)};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
                color: {cs.to_hex(cs.text_accent)};
            }}
            QLabel {{
                color: {cs.to_hex(cs.text_secondary)};
            }}{self._input_box_qss("QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox", border="none", padding=f"{widget_padding}px")}
            QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
                border: 1px solid {cs.to_hex(cs.input_focus_border)};
            }}
            QCheckBox {{
                color: {cs.to_hex(cs.text_primary)};
            }}
            QFrame {{
                background-color: {cs.to_hex(cs.panel_bg)};
                border: none;
                border-radius: {layout.widget_corner_radius}px;
                padding: 0px;
            }}
        """ + self.generate_button_style()

    def generate_config_button_styles(self) -> dict[str, str]:
        """Generate individual button styles for config window buttons."""
        cs = self.color_scheme
        bg = cs.to_hex(cs.button_normal_bg)
        text = cs.to_hex(cs.button_text)
        hover = cs.to_hex(cs.button_hover_bg)
        pressed = cs.to_hex(cs.button_pressed_bg)
        light_border = f"1px solid {cs.to_hex(cs.border_light)}"
        standard = self.generate_push_button_style(
            PushButtonStyleSpec(
                bg=bg, text=text, hover=hover, border=light_border, padding="8px",
            )
        )
        return {
            "generic": self.generate_push_button_style(
                PushButtonStyleSpec(
                    bg=bg, text=text, hover=hover, pressed=pressed,
                    border=light_border, padding="8px", font_size="11px",
                )
            ),
            "compact": self.generate_push_button_style(
                PushButtonStyleSpec(
                    bg=bg, text=text, hover=hover, pressed=pressed,
                    padding="6px 10px", font_size="11px",
                    include_disabled=True, disabled_border="none",
                )
            ),
            "reset": standard,
            "cancel": standard,
            "save": self.generate_push_button_style(
                PushButtonStyleSpec(
                    bg=cs.to_hex(cs.selection_bg),
                    text=cs.to_hex(cs.selection_text),
                    hover=f"rgba({cs.selection_bg[0]}, {cs.selection_bg[1]}, {cs.selection_bg[2]}, 0.8)",
                    border=f"1px solid {cs.to_hex(cs.selection_bg)}",
                    padding="8px",
                )
            ),
        }

    def generate_scope_accent_button_style(self, accent_color: QColor) -> str:
        """Generate a scoped accent button style using this theme's button states."""
        chrome = AccentChromeColors.resolve(accent_color)
        return self.generate_push_button_style(
            PushButtonStyleSpec(
                bg=chrome.background,
                text=chrome.text,
                hover=chrome.hover,
                pressed=chrome.pressed,
                border=chrome.border,
                padding="8px",
                include_disabled=True,
                disabled_border="none",
            )
        )

    def require_config_button_style(self, style_name: str) -> str:
        """Return a named config button style or fail on an undeclared style key."""
        button_styles = self.generate_config_button_styles()
        if style_name not in button_styles:
            available_styles = ", ".join(sorted(button_styles))
            raise KeyError(
                f"Unknown config button style {style_name!r}; "
                f"available styles: {available_styles}."
            )
        return button_styles[style_name]

