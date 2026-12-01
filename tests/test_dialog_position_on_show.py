"""A managed window's placement on show is its own to answer."""

from __future__ import annotations

from PySide6.QtCore import QPoint


def test_a_window_that_places_itself_is_not_moved_to_the_cursor(qapp):
    from pyqt_reactive.services.window_manager import WindowManager
    from pyqt_reactive.widgets.shared.base_form_dialog import BaseManagedWindow

    class PlacedWindow(BaseManagedWindow):
        scope_id = "test::placed-window"

        def position_on_show(self) -> None:
            self.move(QPoint(40, 50))

    window = PlacedWindow()
    window.resize(200, 120)
    window.show()
    for _ in range(10):
        qapp.processEvents()
    try:
        assert window.pos() == QPoint(40, 50), window.pos()
    finally:
        window.close()
        WindowManager.unregister(PlacedWindow.scope_id, window)
