from __future__ import annotations

from dataclasses import fields, replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import pyqt_reactive.widgets.system_monitor as system_monitor_module
from formbridge.services.system_metrics_sampler import SystemMetricsSamplerConfig
from formbridge.services.system_monitor_config import (
    PerformanceGraphColor,
    PerformanceMonitorColors,
    PerformanceMonitorConfig,
)
from pyqt_reactive.widgets.system_monitor import SystemMonitorWidget


class FakeCoreMonitor:
    created: list[FakeCoreMonitor] = []

    def __init__(self, history_length) -> None:
        self.history_length = history_length
        self.__class__.created.append(self)


class FakePersistentMonitor:
    created: list[FakePersistentMonitor] = []

    def __init__(self, update_interval, history_length, *, sampler_config) -> None:
        self.update_interval = update_interval
        self.history_length = history_length
        self.sampler_config = sampler_config
        self.stopped = False
        self.started = False
        self.connected = False
        self.__class__.created.append(self)

    def stop_monitoring(self) -> None:
        self.stopped = True

    def start_monitoring(self) -> None:
        self.started = True

    def connect_signals(self, metrics_callback, error_callback) -> None:
        self.metrics_callback = metrics_callback
        self.error_callback = error_callback
        self.connected = True


class FakeRuntime:
    created: list[FakeRuntime] = []

    def __init__(self, history, live, sampler_config) -> None:
        self.history = history
        self.live = live
        self.sampler_config = sampler_config
        self.__class__.created.append(self)

    @classmethod
    def from_config(cls, config: PerformanceMonitorConfig) -> FakeRuntime:
        return cls(
            history=FakeCoreMonitor(config.calculated_max_data_points),
            live=FakePersistentMonitor(
                config.update_interval_seconds,
                config.calculated_max_data_points,
                sampler_config=config.sampler_config,
            ),
            sampler_config=config.sampler_config,
        )


class FakeCurve:
    def __init__(self) -> None:
        self.pens: list[object] = []
        self.data_calls: list[dict[str, object]] = []

    def setPen(self, pen) -> None:  # noqa: N802 - mirrors the Qt API
        self.pens.append(pen)

    def setData(self, *args, **kwargs) -> None:  # noqa: N802 - mirrors the Qt API
        del args
        self.data_calls.append(kwargs)

    def setClipToView(self, enabled: bool) -> None:  # noqa: N802 - mirrors the Qt API
        self.clip_to_view = enabled

    def setDownsampling(self, **kwargs) -> None:  # noqa: N802 - mirrors the Qt API
        self.downsampling = kwargs


class FakePlot:
    def __init__(self) -> None:
        self.opengl_calls: list[bool] = []
        self.grid_calls: list[tuple[bool, bool, float]] = []
        self.ranges: list[tuple[float, float, int]] = []

    def useOpenGL(self, enabled: bool) -> None:  # noqa: N802 - mirrors the Qt API
        self.opengl_calls.append(enabled)

    def showGrid(self, *, x: bool, y: bool, alpha: float) -> None:  # noqa: N802
        self.grid_calls.append((x, y, alpha))

    def setXRange(  # noqa: N802 - mirrors the Qt API
        self,
        left: float,
        right: float,
        *,
        padding: int,
    ) -> None:
        self.ranges.append((left, right, padding))


class FakePyqtgraph:
    def __init__(self) -> None:
        self.options: list[tuple[str, object]] = []

    def setConfigOption(self, name: str, value) -> None:  # noqa: N802
        self.options.append((name, value))

    @staticmethod
    def mkPen(color: str, *, width: float):  # noqa: N802 - mirrors pyqtgraph
        return color, width


def fake_widget(config: PerformanceMonitorConfig, *, with_plots: bool = True):
    if system_monitor_module.pg is None:
        system_monitor_module.pg = FakePyqtgraph()
    methods = {
        name: method
        for name, method in vars(SystemMonitorWidget).items()
        if callable(method) and not name.startswith("__")
    }
    widget_type = type("FakeSystemMonitorWidget", (SimpleNamespace,), methods)
    old_persistent = FakePersistentMonitor(
        config.update_interval_seconds,
        config.calculated_max_data_points,
        sampler_config=config.sampler_config,
    )
    attributes = {
        "monitor_config": config,
        "runtime": SimpleNamespace(history=object(), live=old_persistent),
        "_history_length": 1,
        "_history_x": object(),
        "_history_cpu": object(),
        "_history_ram": object(),
        "_history_gpu": object(),
        "_history_vram": object(),
        "_history_update_interval": config.update_interval_seconds,
        "_last_plot_history": config.history_duration_seconds,
        "_gpu_series_visible": True,
        "_vram_series_visible": True,
        "on_metrics_updated": Mock(),
        "on_metrics_error": Mock(),
    }
    if with_plots:
        attributes.update(
            cpu_gpu_plot=FakePlot(),
            ram_vram_plot=FakePlot(),
            cpu_curve=FakeCurve(),
            ram_curve=FakeCurve(),
            gpu_curve=FakeCurve(),
            vram_curve=FakeCurve(),
            _plot_opengl_enabled=False,
        )
    return widget_type(**attributes), old_persistent


def test_performance_monitor_defaults_to_stable_raster_rendering(monkeypatch) -> None:
    fake_pg = FakePyqtgraph()
    monkeypatch.setattr(system_monitor_module, "pg", fake_pg)
    config = PerformanceMonitorConfig()
    widget, _old_persistent = fake_widget(config, with_plots=True)

    enabled = SystemMonitorWidget._configure_plot_acceleration(widget)

    assert config.use_opengl is False
    assert enabled is False
    assert ("enableExperimental", False) in fake_pg.options
    assert widget.cpu_gpu_plot.opengl_calls == [False]
    assert widget.ram_vram_plot.opengl_calls == [False]


@pytest.mark.parametrize(
    ("field_name", "value", "expected_interval", "expected_history"),
    (
        ("update_fps", 5.0, 0.2, 300),
        ("history_duration_seconds", 30.0, 0.1, 300),
        ("max_data_points", 47, 0.1, 47),
    ),
)
def test_each_sampling_history_leaf_rebuilds_owned_monitors(
    monkeypatch,
    field_name,
    value,
    expected_interval,
    expected_history,
) -> None:
    FakeCoreMonitor.created.clear()
    FakePersistentMonitor.created.clear()
    FakeRuntime.created.clear()
    monkeypatch.setattr(system_monitor_module, "SystemMonitorRuntime", FakeRuntime)
    original = PerformanceMonitorConfig()
    widget, old_persistent = fake_widget(original)
    updated = replace(original, **{field_name: value})

    SystemMonitorWidget.update_config(widget, updated)

    assert old_persistent.stopped is True
    assert widget.monitor_config is updated
    assert widget.runtime.history is FakeCoreMonitor.created[-1]
    assert widget.runtime.history.history_length == expected_history
    assert widget.runtime.live.update_interval == expected_interval
    assert widget.runtime.live.history_length == expected_history
    assert widget.runtime.live.started is True
    assert widget.runtime.live.connected is True


@pytest.mark.parametrize(
    ("field_name", "value"),
    (
        ("enable_gpu_monitoring", False),
        ("gpu_temperature_monitoring", False),
        ("cpu_frequency_monitoring", False),
        ("gpu_refresh_seconds", 0.25),
        ("cpu_frequency_refresh_seconds", 2.0),
    ),
)
def test_each_sampler_leaf_rebuilds_monitor_with_exact_nominal_policy(
    monkeypatch,
    field_name,
    value,
) -> None:
    FakeCoreMonitor.created.clear()
    FakePersistentMonitor.created.clear()
    FakeRuntime.created.clear()
    monkeypatch.setattr(system_monitor_module, "SystemMonitorRuntime", FakeRuntime)
    original = PerformanceMonitorConfig()
    widget, old_persistent = fake_widget(original)
    sampler_config = replace(original.sampler_config, **{field_name: value})
    updated = replace(original, sampler_config=sampler_config)

    SystemMonitorWidget.update_config(widget, updated)

    assert old_persistent.stopped is True
    assert widget.runtime.sampler_config is sampler_config
    assert getattr(widget.runtime.sampler_config, field_name) == value


@pytest.mark.parametrize(
    ("field_name", "value"),
    (
        ("show_grid", False),
        ("antialiasing", False),
        ("use_opengl", True),
        ("line_width", 7.0),
        (
            "colors",
            PerformanceMonitorColors(
                cpu=PerformanceGraphColor.RED,
                ram=PerformanceGraphColor.BLUE,
                gpu=PerformanceGraphColor.YELLOW,
                vram=PerformanceGraphColor.WHITE,
            ),
        ),
    ),
)
def test_each_plot_leaf_reconfigures_existing_plots(
    monkeypatch,
    field_name,
    value,
) -> None:
    fake_pg = FakePyqtgraph()
    monkeypatch.setattr(system_monitor_module, "pg", fake_pg)
    original = PerformanceMonitorConfig()
    widget, old_persistent = fake_widget(original, with_plots=True)
    updated = replace(original, **{field_name: value})

    SystemMonitorWidget.update_config(widget, updated)

    assert old_persistent.stopped is False
    assert widget.monitor_config is updated
    assert widget.cpu_gpu_plot.grid_calls[-1][:2] == (
        updated.show_grid,
        updated.show_grid,
    )
    assert widget.ram_vram_plot.grid_calls[-1][:2] == (
        updated.show_grid,
        updated.show_grid,
    )
    assert widget.cpu_gpu_plot.opengl_calls[-1] is updated.use_opengl
    assert widget.ram_vram_plot.opengl_calls[-1] is updated.use_opengl
    assert ("antialias", updated.antialiasing) in fake_pg.options
    assert widget.cpu_curve.data_calls[-1]["antialias"] is updated.antialiasing
    assert widget.cpu_curve.pens[-1] == (
        updated.colors.cpu,
        updated.line_width,
    )
    assert widget.ram_curve.pens[-1] == (
        updated.colors.ram,
        updated.line_width,
    )


def test_history_duration_leaf_updates_plot_window_with_fixed_sample_capacity(
    monkeypatch,
) -> None:
    fake_pg = FakePyqtgraph()
    monkeypatch.setattr(system_monitor_module, "pg", fake_pg)
    original = PerformanceMonitorConfig(max_data_points=47)
    widget, old_persistent = fake_widget(original, with_plots=True)
    updated = replace(original, history_duration_seconds=30.0)

    SystemMonitorWidget.update_config(widget, updated)

    assert old_persistent.stopped is False
    assert widget.cpu_gpu_plot.ranges[-1] == (-30.0, 0.0, 0)
    assert widget.ram_vram_plot.ranges[-1] == (-30.0, 0.0, 0)


def test_retained_config_leaves_have_one_field_behavior_cases() -> None:
    direct_fields = {field.name for field in fields(PerformanceMonitorConfig)}
    sampler_fields = {field.name for field in fields(SystemMetricsSamplerConfig)}

    assert direct_fields == {
        "update_fps",
        "history_duration_seconds",
        "max_data_points",
        "sampler_config",
        "show_grid",
        "antialiasing",
        "use_opengl",
        "line_width",
        "colors",
    }
    assert sampler_fields == {
        "enable_gpu_monitoring",
        "gpu_temperature_monitoring",
        "cpu_frequency_monitoring",
        "gpu_refresh_seconds",
        "cpu_frequency_refresh_seconds",
    }


def test_monitor_colors_are_a_declared_nested_type() -> None:
    colors = PerformanceMonitorColors(
        cpu=PerformanceGraphColor.RED,
        ram=PerformanceGraphColor.BLUE,
        gpu=PerformanceGraphColor.YELLOW,
        vram=PerformanceGraphColor.WHITE,
    )

    config = PerformanceMonitorConfig(colors=colors)

    assert config.colors is colors
    assert tuple(field.name for field in fields(PerformanceMonitorColors)) == (
        "cpu",
        "ram",
        "gpu",
        "vram",
    )


def test_monitor_colors_are_closed_nominal_choices() -> None:
    with pytest.raises(TypeError):
        PerformanceMonitorColors(cpu="not-a-qt-color")

    assert all(isinstance(color, str) for color in PerformanceGraphColor)


def test_embedded_monitor_height_fits_info_and_action_panels(
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(SystemMonitorWidget, "_load_pyqtgraph_async", lambda self: None)
    monkeypatch.setattr(SystemMonitorWidget, "start_monitoring", lambda self: None)
    widget = SystemMonitorWidget()
    layout = widget.layout()
    layout.removeWidget(widget.manager_header.header)
    widget.manager_header.header.hide()

    try:
        widget.resize(1024, widget.embedded_content_height)
        widget.show()
        qapp.processEvents()

        widget.resize(1024, widget.embedded_content_height)
        qapp.processEvents()
        assert widget.info_widget.height() >= widget.info_widget.sizeHint().height()
        assert widget.button_panel.height() >= widget.button_panel.sizeHint().height()
    finally:
        widget.close()


def test_embedded_monitor_content_fills_height_after_header_is_dock_chrome(
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(SystemMonitorWidget, "_load_pyqtgraph_async", lambda self: None)
    monkeypatch.setattr(SystemMonitorWidget, "start_monitoring", lambda self: None)
    widget = SystemMonitorWidget()
    layout = widget.layout()
    layout.removeWidget(widget.manager_header.header)
    widget.manager_header.header.hide()

    try:
        widget.resize(1024, widget.embedded_content_height)
        widget.show()
        qapp.processEvents()

        widget.resize(1024, widget.embedded_content_height)
        qapp.processEvents()
        content_geometry = layout.itemAt(0).geometry()
        margins = layout.contentsMargins()
        assert content_geometry.top() == margins.top()
        assert content_geometry.bottom() == widget.rect().bottom() - margins.bottom()
    finally:
        widget.close()


def test_compact_plot_layout_removes_outer_padding_and_preserves_axis_labels() -> None:
    calls: list[tuple[str, object]] = []

    class Layout:
        def setContentsMargins(self, *margins) -> None:  # noqa: N802
            calls.append(("layout_margins", margins))

        def setHorizontalSpacing(self, spacing: int) -> None:  # noqa: N802
            calls.append(("horizontal_spacing", spacing))

        def setVerticalSpacing(self, spacing: int) -> None:  # noqa: N802
            calls.append(("vertical_spacing", spacing))

    class PlotItem:
        layout = Layout()

        def setContentsMargins(self, *margins) -> None:  # noqa: N802
            calls.append(("item_margins", margins))

        def hideButtons(self) -> None:  # noqa: N802
            calls.append(("hide_buttons", True))

    class Axis:
        def __init__(self, name: str) -> None:
            self.name = name

        def setTextPen(self, pen) -> None:  # noqa: N802
            calls.append((f"{self.name}_pen", pen))

        def setStyle(self, **style) -> None:  # noqa: N802
            calls.append((f"{self.name}_style", style))

        def setWidth(self, width: int) -> None:  # noqa: N802
            calls.append((f"{self.name}_width", width))

        def setHeight(self, height: int) -> None:  # noqa: N802
            calls.append((f"{self.name}_height", height))

    class ViewBox:
        def setDefaultPadding(self, padding: int) -> None:  # noqa: N802
            calls.append(("view_padding", padding))

    class Plot:
        plot_item = PlotItem()
        axes = {"left": Axis("left"), "bottom": Axis("bottom")}
        view_box = ViewBox()

        def setContentsMargins(self, *margins) -> None:  # noqa: N802
            calls.append(("plot_margins", margins))

        def getPlotItem(self):  # noqa: N802
            return self.plot_item

        def getAxis(self, name: str):  # noqa: N802
            return self.axes[name]

        def getViewBox(self):  # noqa: N802
            return self.view_box

    SystemMonitorWidget._configure_compact_plot_layout(Plot())

    assert ("plot_margins", (0, 0, 0, 0)) in calls
    assert ("layout_margins", (0, 0, 0, 0)) in calls
    assert ("horizontal_spacing", 0) in calls
    assert ("left_width", SystemMonitorWidget.PLOT_LEFT_AXIS_WIDTH) in calls
    assert ("bottom_height", 0) in calls
    assert ("view_padding", 0) in calls
