"""Tests for hoisted Android glyph fonts, package font resources, scrolled pages, and layout metrics."""

from __future__ import annotations

from importlib import resources

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

import pyqt_reactive.android as android_package  # noqa: E402
from pyqt_reactive.android.glyph_fonts import GLYPH_FONT_FILES, NAMED_FAMILIES, install_glyph_fonts  # noqa: E402
from pyqt_reactive.widgets.layout_metrics import (  # noqa: E402
    UiGap,
    delete_layout_widgets,
    drain_layout_items,
)
from pyqt_reactive.widgets.scrolled_page import QtScrolledPage  # noqa: E402
from pyqt_reactive.widgets.shared.reflowing_vertical_scroll_area import (  # noqa: E402
    ReflowingVerticalScrollArea,
)


def test_install_glyph_fonts_registers_bundled_noto_families_idempotently(
    qapp: QApplication,
) -> None:
    kept = QFont(qapp.font())
    installed: tuple[str, ...] = ()
    try:
        installed = install_glyph_fonts(qapp)
        second = install_glyph_fonts(qapp)
        assert installed == second
        assert len(installed) >= 4
        known = set(QFontDatabase.families())
        assert set(installed).issubset(known)
    finally:
        for family in (*NAMED_FAMILIES, kept.family(), *installed):
            QFont.removeSubstitutions(family)
        qapp.setFont(kept)


def test_bundled_glyph_font_resources_and_license_are_traversable() -> None:
    font_dir = resources.files(android_package).joinpath("fonts")
    for name in (*GLYPH_FONT_FILES, "OFL.txt"):
        entry = font_dir.joinpath(name)
        assert entry.is_file()
        assert len(entry.read_bytes()) > 1000


def test_qt_scrolled_page_inherits_reflowing_scroll_area_and_releases_resources(
    qapp: QApplication,
) -> None:
    released: list[str] = []

    class TrackedPage(QtScrolledPage):
        def _release_page_resources(self) -> None:
            released.append("released")

    page = TrackedPage()
    assert isinstance(page, ReflowingVerticalScrollArea)
    page.column.addWidget(QLabel("item", page))
    assert page.column.count() == 1
    page.release_page()
    assert released == ["released"]


def test_layout_metrics_gap_drain_and_delete_widgets(qapp: QApplication) -> None:
    host = QWidget()
    try:
        layout = QVBoxLayout(host)
        assert int(UiGap.normal) == 4
        assert UiGap.normal.scaled(150) == 6
        first = QLabel("one", host)
        second = QLabel("two", host)
        layout.addWidget(first)
        layout.addSpacing(int(UiGap.normal))
        layout.addWidget(second)
        assert layout.count() == 3

        drain_layout_items(layout, keep=1)
        assert layout.count() == 1
        assert first.parent() is host

        delete_layout_widgets(layout)
        assert layout.count() == 0
        assert second.parent() is None
    finally:
        host.deleteLater()
