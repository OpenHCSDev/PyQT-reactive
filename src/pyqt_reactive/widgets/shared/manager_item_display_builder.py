"""Declarative manager item display construction."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field



logger = logging.getLogger(__name__)

FieldFormatter = Callable[[object], str | None]


@dataclass(frozen=True)
class ListItemFormat:
    """Type-safe declarative configuration for list item display format."""

    first_line: tuple[str, ...] = ()
    preview_line: tuple[str, ...] = ()
    detail_line_field: str | None = None
    formatters: dict[str, FieldFormatter] = field(default_factory=dict)
    append_signature_diff_fields: bool = True

    def __post_init__(self) -> None:
        """Reject string-named or otherwise non-callable formatter dispatch."""
        invalid_paths = tuple(
            field_path
            for field_path, formatter in self.formatters.items()
            if not callable(formatter)
        )
        if invalid_paths:
            raise TypeError(
                "List-item formatters must be callables for paths: "
                + ", ".join(invalid_paths)
            )


