"""Android's pixel-sized theme fonts become point sizes of the same number, so they follow the
logical DPI where Qt puts the remainder of a rounded pixel ratio (`toad.qt.android`)."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pyqt_reactive.android import fonts_in_points  # noqa: E402
from pyqt_reactive.android.runtime import _THEME_FONT_CLASSES  # noqa: E402


@pytest.fixture
def application():
    app = QApplication.instance() or QApplication([])
    kept = QFont(QApplication.font())
    kept_by_class = {name: QFont(QApplication.font(name)) for name in _THEME_FONT_CLASSES}
    yield app
    QApplication.setFont(kept)
    for name, cls_font in kept_by_class.items():
        QApplication.setFont(cls_font, name)


def test_the_theme_fonts_keep_their_number_in_points_and_a_class_keeps_its_own(application):
    default = QFont(QApplication.font())
    default.setPixelSize(16)
    QApplication.setFont(default)
    button = QFont(default)
    button.setPixelSize(20)
    button.setBold(True)
    QApplication.setFont(button, "QPushButton")

    fonts_in_points()

    assert (QApplication.font().pixelSize(), QApplication.font().pointSizeF()) == (-1, 16.0)
    kept = QApplication.font("QPushButton")
    assert (kept.pixelSize(), kept.pointSizeF(), kept.bold()) == (-1, 20.0, True)
    assert QApplication.font("QLabel").pointSizeF() == 16.0
