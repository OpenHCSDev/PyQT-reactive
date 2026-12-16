"""Color scheme resolution contracts for themed widgets."""

from __future__ import annotations

from dataclasses import dataclass

from pyqt_reactive.theming.color_scheme import ColorScheme


@dataclass(frozen=True, slots=True)
class WidgetTheme:
    """Resolved color declaration for themed widgets."""

    scheme: ColorScheme

    @classmethod
    def from_optional(cls, provided_scheme: ColorScheme | None) -> "WidgetTheme":
        scheme = provided_scheme if provided_scheme is not None else ColorScheme()
        return cls(scheme=scheme)
