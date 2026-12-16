"""
System Monitor Widget for PySide6
Real-time system monitoring with CPU, RAM, GPU, and VRAM usage graphs.
Migrated from Textual TUI with full feature parity.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QFrame, QGridLayout, QSizePolicy, QSplitter
)
from PySide6.QtCore import QMutex, QMutexLocker, QThread, QTimer, Signal, Qt
from PySide6.QtGui import QFont, QResizeEvent

from formbridge.services.system_metrics_sampler import SystemMetrics, SystemMetricsSampler
from formbridge.services.system_monitor_config import PerformanceMonitorConfig
from formbridge.services.system_monitor_core import SystemMetricsHistory, SystemMonitorCore
from pyqt_reactive.animation import queue_visual_frame_callback
from pyqt_reactive.services.system_monitor_actions import (
    SystemMonitorAction,
    SystemMonitorExtraAction,
)
from pyqt_reactive.theming import ColorScheme
from pyqt_reactive.widgets.shared.button_panel import ButtonPanel
from pyqt_reactive.widgets.shared.manager_ui_scaffold import create_manager_header

# Lazy import of PyQtGraph to avoid blocking startup. PyQtGraph imports cupy at
# module level, so the presentation backend is selected only after that import.
pg = None  # Will be set when pyqtgraph is imported

logger = logging.getLogger(__name__)


class SystemMonitorGraphLayout(Enum):
    """Graph arrangements with member-owned placement and transition policy."""

    def __new__(
        cls,
        toggle_label: str,
        positions: tuple[tuple[int, int], tuple[int, int]],
        successor: Callable[[], SystemMonitorGraphLayout],
    ) -> SystemMonitorGraphLayout:
        member = object.__new__(cls)
        member._value_ = toggle_label
        member.toggle_label = toggle_label
        member.positions = positions
        member._successor = successor
        return member

    SIDE_BY_SIDE = (
        "Stack",
        ((0, 0), (0, 1)),
        lambda: SystemMonitorGraphLayout.STACKED,
    )
    STACKED = (
        "Side-by-Side",
        ((0, 0), (1, 0)),
        lambda: SystemMonitorGraphLayout.SIDE_BY_SIDE,
    )

    def successor(self) -> SystemMonitorGraphLayout:
        """Return the member-declared next layout."""

        return self._successor()

    def arrange(self, layout: QGridLayout, widgets: tuple[QWidget, QWidget]) -> None:
        """Apply this member's declared grid positions."""

        for widget, (row, column) in zip(widgets, self.positions, strict=True):
            layout.addWidget(widget, row, column)


class SystemMonitorPresentationBackend(Enum):
    """Monitoring presentations with member-owned lifecycle leaves."""

    def __new__(
        cls,
        widget_factory: Callable[[SystemMonitorWidget], QWidget],
        presenter: Callable[[SystemMonitorWidget, SystemMetrics], None],
        cleanup: Callable[[SystemMonitorWidget], None],
        activation_message: str,
    ) -> SystemMonitorPresentationBackend:
        member = object.__new__(cls)
        member._value_ = activation_message
        member._widget_factory = widget_factory
        member._presenter = presenter
        member._cleanup = cleanup
        member.activation_message = activation_message
        return member

    LOADING = (
        lambda widget: widget.create_loading_placeholder(),
        lambda _widget, _metrics: None,
        lambda _widget: None,
        "Loading system monitor",
    )
    PYQTGRAPH = (
        lambda widget: widget.create_pyqtgraph_section(),
        lambda widget, metrics: widget._queue_pyqtgraph_plot_update(metrics),
        lambda widget: widget._cleanup_pyqtgraph_presentation(),
        "Switched to PyQtGraph UI",
    )
    FALLBACK = (
        lambda widget: widget.create_fallback_section(),
        lambda widget, metrics: widget.update_fallback_display(metrics),
        lambda _widget: None,
        "Switched to fallback UI (PyQtGraph not available)",
    )

    def create_widget(self, widget: SystemMonitorWidget) -> QWidget:
        """Create this backend's presentation widget."""

        return self._widget_factory(widget)

    def present(self, widget: SystemMonitorWidget, metrics: SystemMetrics) -> None:
        """Present metrics through this backend's leaf."""

        self._presenter(widget, metrics)

    def cleanup(self, widget: SystemMonitorWidget) -> None:
        """Release resources owned by this backend."""

        self._cleanup(widget)


class PersistentSystemMonitorThread(QThread):
    """Persistent thread that continuously collects system metrics."""

    metrics_updated = Signal(object)
    error_occurred = Signal(str)

    def __init__(
        self,
        update_interval: float = 1.0,
        history_length: int = 60,
        *,
        sampler: SystemMetricsSampler,
    ):
        super().__init__()
        self.update_interval = update_interval
        self._stop_requested = False
        self._is_running = False
        self._sampler = sampler
        self._mutex = QMutex()
        self._history = SystemMonitorCore(history_length=history_length)

    def __del__(self):
        if self._is_running:
            self.stop_monitoring()

    def run(self):
        """Main thread loop - continuously collect metrics."""
        logger.debug("Persistent system monitor thread started")

        while not self._stop_requested:
            try:
                metrics = self._collect_metrics()
                with QMutexLocker(self._mutex):
                    self._history.record_metrics(metrics)
                self.metrics_updated.emit(metrics)

                sleep_ms = int(self.update_interval * 1000)
                sleep_chunks = max(1, sleep_ms // 100)
                chunk_size = sleep_ms // sleep_chunks

                for _ in range(sleep_chunks):
                    if self._stop_requested:
                        break
                    self.msleep(chunk_size)

            except Exception as e:
                logger.warning(f"Error collecting system metrics: {e}")
                self.error_occurred.emit(str(e))
                for _ in range(20):
                    if self._stop_requested:
                        break
                    self.msleep(100)

        logger.debug("Persistent system monitor thread stopped")
        self._sampler.close()

    def _collect_metrics(self) -> SystemMetrics:
        """Collect all system metrics in one go."""
        try:
            return self._sampler.collect_metrics()
        except Exception as e:
            logger.warning(f"Error in metrics collection: {e}")
            return SystemMetrics.error()

    def start_monitoring(self) -> None:
        """Start the monitoring thread."""
        if not self._is_running:
            self.start()
            self._is_running = True
            logger.debug("Persistent system monitor started")

    def stop_monitoring(self) -> None:
        """Stop the monitoring thread and wait for clean shutdown."""
        self._stop_requested = True
        self._sampler.close()
        if self._is_running:
            logger.debug("Stopping persistent system monitor...")
            if not self.wait(2000):
                logger.warning("System monitor thread did not stop cleanly, terminating...")
                self.terminate()
                self.wait(1000)
            self._is_running = False
            logger.debug("Persistent system monitor stopped")

    def get_current_metrics(self) -> SystemMetrics:
        """Get the current cached metrics (thread-safe)."""
        with QMutexLocker(self._mutex):
            return self._history.get_metrics()

    def get_history_data(self) -> SystemMetricsHistory:
        """Get historical data (thread-safe)."""
        with QMutexLocker(self._mutex):
            return self._history.get_history_data()

    def connect_signals(self, metrics_callback=None, error_callback=None) -> None:
        """Connect callbacks to the monitoring thread signals."""
        if metrics_callback:
            self.metrics_updated.connect(metrics_callback, Qt.ConnectionType.QueuedConnection)
        if error_callback:
            self.error_occurred.connect(error_callback, Qt.ConnectionType.QueuedConnection)

    def set_update_interval(self, interval: float) -> None:
        """Set the update interval in seconds."""
        self.update_interval = interval


@dataclass(frozen=True, slots=True)
class SystemMonitorRuntime:
    """History and live-sampling resources built from one monitor config."""

    history: SystemMonitorCore
    live: PersistentSystemMonitorThread

    @classmethod
    def from_config(cls, config: PerformanceMonitorConfig) -> SystemMonitorRuntime:
        """Build the complete runtime while resolving sampler policy once."""

        history_length = config.calculated_max_data_points
        thread = PersistentSystemMonitorThread(
            update_interval=config.update_interval_seconds,
            history_length=history_length,
            sampler=SystemMetricsSampler(config.sampler_config),
        )
        return cls(
            history=SystemMonitorCore(history_length=history_length),
            live=thread,
        )


class SystemMonitorWidget(QWidget):
    """
    PySide6 System Monitor Widget.
    
    Displays real-time system metrics with graphs for CPU, RAM, GPU, and VRAM usage.
    Provides the same functionality as the Textual SystemMonitorTextual widget.
    """

    PLOT_LEFT_AXIS_WIDTH = 30
    BUTTON_GRID_COLUMNS = 0  # Single row (all buttons next to each other)
    
    # Signals
    metrics_updated = Signal(object)  # Emits SystemMetrics.
    embedded_content_height_changed = Signal(int)
    _pyqtgraph_loaded = Signal()  # Internal signal for async pyqtgraph loading
    _pyqtgraph_failed = Signal()  # Internal signal for async pyqtgraph loading failure
    
    # Button action signals
    show_global_config = Signal()  # Request to show global config
    show_log_viewer = Signal()  # Request to show log viewer
    show_custom_functions = Signal()  # Request to show custom functions manager
    
    def __init__(self,
                 color_scheme: Optional[ColorScheme] = None,
                 config: Optional[PerformanceMonitorConfig] = None,
                 extra_actions: Sequence[SystemMonitorExtraAction] = (),
                 parent=None):
        """
        Initialize the system monitor widget.

        Args:
            color_scheme: Color scheme for styling (optional, uses default if None)
            config: System monitor configuration (optional, uses default if None)
            extra_actions: Optional domain-specific buttons appended after the built-in actions
            parent: Parent widget
        """
        super().__init__(parent)

        self._button_configs: list[tuple[str, str, str]] = [
            action.button_config for action in SystemMonitorAction
        ]
        self._action_executors: dict[str, Callable[[], None]] = {
            action.value: partial(action.invoke, self)
            for action in SystemMonitorAction
        }
        for extra_action in extra_actions:
            if extra_action.action_id in self._action_executors:
                raise ValueError(
                    f"Duplicate system monitor action_id {extra_action.action_id!r}."
                )
            self._button_configs.append(extra_action.button_config)
            self._action_executors[extra_action.action_id] = extra_action.callback

        # Initialize configuration
        self.monitor_config = config or PerformanceMonitorConfig()

        self.color_scheme = color_scheme or ColorScheme()

        self.runtime = SystemMonitorRuntime.from_config(self.monitor_config)

        # These declaration instances must exist before setup_ui() creates the
        # loading presentation and initial graph layout.
        self._graph_layout_mode = SystemMonitorGraphLayout.SIDE_BY_SIDE
        self._presentation_backend = SystemMonitorPresentationBackend.LOADING

        # Delay monitoring start until widget is shown (fixes WSL2 hanging)
        self._monitoring_started = False

        # Required height of the content when the manager header is presented as
        # native dock chrome. The value is derived from the owned child layouts.
        self._embedded_content_height = 0

        # Plot update state. Curves use a fixed relative x-axis and update only
        # when new metric samples arrive.
        self._last_plot_history = None
        self._history_update_interval = None
        self._plot_point_budget = 2000
        self._history_length = 0
        self._history_x = None
        self._history_cpu = None
        self._history_ram = None
        self._history_gpu = None
        self._history_vram = None
        self._gpu_series_visible = False
        self._vram_series_visible = False
        self._plot_opengl_enabled = False

        # Setup UI
        self.setup_ui()
        self.setup_connections()

        # Set size policy to minimum - let surrounding widgets expand into this space
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        # Set minimum size for usability - more vertically compact
        self.setMinimumSize(200, 80)

        logger.debug("System monitor widget initialized")

    def create_loading_placeholder(self) -> QWidget:
        """
        Create a simple loading placeholder shown while PyQtGraph loads.

        Returns:
            Simple loading label widget
        """
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
        from PySide6.QtCore import Qt

        placeholder = QWidget()
        layout = QVBoxLayout(placeholder)

        label = QLabel("Loading system monitor...")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label)

        return placeholder

    def _load_pyqtgraph_async(self):
        """
        Load PyQtGraph asynchronously using QTimer to avoid blocking.

        We use QTimer instead of threading because Python's GIL causes background
        thread imports to block the main thread anyway. By using QTimer with a delay,
        we give the user time to interact with the UI before the import happens.
        """
        # Load immediately - no artificial delay
        QTimer.singleShot(0, self._import_pyqtgraph_main_thread)
        logger.info("PyQtGraph loading...")

    def _import_pyqtgraph_main_thread(self):
        """Import PyQtGraph in main thread after delay."""
        global pg

        try:
            logger.info("⏳ Loading PyQtGraph (UI will freeze for ~8 seconds)...")
            logger.info("📦 Importing pyqtgraph module...")
            import pyqtgraph as pg_module
            logger.info("📦 PyQtGraph module imported")

            logger.info("🔧 Initializing PyQtGraph (loading GPU libraries: cupy, numpy, etc.)...")
            pg = pg_module
            logger.info("✅ PyQtGraph loaded successfully (GPU libraries ready)")

            # Flush logs so startup screen can read them
            import logging as _logging
            for _h in _logging.getLogger().handlers:
                try:
                    _h.flush()
                except Exception:
                    pass

            # Schedule UI switch on next event loop tick so startup screen can update
            from PySide6.QtCore import QTimer as _QTimer
            _QTimer.singleShot(
                0,
                lambda: self._activate_presentation_backend(
                    SystemMonitorPresentationBackend.PYQTGRAPH
                ),
            )
        except ImportError as e:
            logger.warning(f"❌ PyQtGraph not available: {e}")

            # Schedule fallback switch similarly
            from PySide6.QtCore import QTimer as _QTimer
            _QTimer.singleShot(
                0,
                lambda: self._activate_presentation_backend(
                    SystemMonitorPresentationBackend.FALLBACK
                ),
            )

    def _activate_presentation_backend(
        self,
        backend: SystemMonitorPresentationBackend,
    ) -> None:
        """Replace the current presentation through one declared backend."""

        old_widget = self.monitoring_widget
        self.graphs_layout.removeWidget(old_widget)
        old_widget.deleteLater()
        self._presentation_backend = backend
        self.monitoring_widget = backend.create_widget(self)
        self.graphs_layout.addWidget(self.monitoring_widget)
        logger.info(backend.activation_message)

    def showEvent(self, event):
        """Handle widget show event - start monitoring when widget becomes visible."""
        super().showEvent(event)
        if not self._monitoring_started:
            # Start monitoring only when widget is actually shown
            # This prevents WSL2 hanging issues during initialization
            self.start_monitoring()
            self._monitoring_started = True
            logger.debug("System monitoring started on widget show")

    def resizeEvent(self, event: QResizeEvent):
        """Handle widget resize - adjust font sizes dynamically."""
        super().resizeEvent(event)
        # Defer font size update until after layout is complete
        if hasattr(self, 'info_widget'):
            # Use a timer to update after the layout has settled
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._update_font_sizes_from_panel)

    def closeEvent(self, event):
        """Handle widget close event - cleanup resources."""
        self.cleanup()
        super().closeEvent(event)

    def __del__(self):
        """Destructor - ensure cleanup happens."""
        try:
            self.cleanup()
        except:
            pass  # Ignore errors during destruction

    def _update_font_sizes_from_panel(self):
        """Update font sizes based on the actual info panel width."""
        if not hasattr(self, 'info_widget'):
            return

        # Use the actual info panel width, not the whole widget width
        panel_width = self.info_widget.width()

        # Larger font sizes for better readability
        # Label font: 10-13pt based on panel width
        label_size = max(10, min(13, panel_width // 50))

        # Update all label fonts
        if hasattr(self, 'cpu_cores_label'):
            for label_pair in [
                self.cpu_cores_label, self.cpu_freq_label,
                self.ram_total_label, self.ram_used_label,
                self.gpu_name_label, self.gpu_temp_label, self.vram_label
            ]:
                # Update key label
                key_font = QFont("Arial", label_size)
                label_pair[0].setFont(key_font)

                # Update value label (bold)
                value_font = QFont("Arial", label_size)
                value_font.setBold(True)
                label_pair[1].setFont(value_font)

        self.info_widget.updateGeometry()
        self.button_panel.updateGeometry()
        self._refresh_embedded_content_height()

    @property
    def embedded_content_height(self) -> int:
        """Return the minimum non-clipping height for embedded content."""

        return self._embedded_content_height

    def _refresh_embedded_content_height(self) -> None:
        """Project owned child size requirements into the embedded height."""

        info_height = max(
            self.info_widget.minimumSizeHint().height(),
            self.info_widget.sizeHint().height(),
        )
        button_height = max(
            self.button_panel.minimumSizeHint().height(),
            self.button_panel.sizeHint().height(),
        )
        margins = self.layout().contentsMargins()
        required_height = (
            info_height
            + self.left_splitter.handleWidth()
            + button_height
            + margins.top()
            + margins.bottom()
        )
        if required_height == self._embedded_content_height:
            return

        self.left_splitter.setSizes([info_height, button_height])
        self._embedded_content_height = required_height
        self.embedded_content_height_changed.emit(required_height)
    
    def setup_ui(self):
        """Setup the user interface with proper splitter hierarchy."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(2, 2, 2, 2)
        main_layout.setSpacing(2)

        # Header (title + status) - similar to AbstractManagerWidget
        self.manager_header = create_manager_header(
            title="System Monitor",
            color_scheme=self.color_scheme,
            enable_status_scrolling=False,
        )
        self.title_layout = self.manager_header.title_layout
        self.status_label = self.manager_header.status_label
        main_layout.addWidget(self.manager_header.header)

        # MAIN HSPLIT: Left side (with nested VSPLIT) | Right side (graphs)
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)

        # LEFT SIDE: VSPLIT with System Info (top) and Buttons (bottom)
        left_side = self._create_left_side_with_vsplit()
        self.main_splitter.addWidget(left_side)

        # RIGHT SIDE: Performance Monitor (graphs)
        self.graphs_container = QWidget()
        self.graphs_container.setMinimumSize(1, 1)  # Allow to shrink to minimum
        self.graphs_layout = QVBoxLayout(self.graphs_container)
        self.graphs_layout.setContentsMargins(0, 0, 0, 0)
        self.graphs_layout.setSpacing(0)

        # Start with loading placeholder
        self.monitoring_widget = self._presentation_backend.create_widget(self)
        self.graphs_layout.addWidget(self.monitoring_widget)

        self.main_splitter.addWidget(self.graphs_container)

        # Set sizes: smaller left side, larger graphs area
        self.main_splitter.setSizes([80, 240])
        self.main_splitter.setStretchFactor(0, 0)  # Don't expand left side
        self.main_splitter.setStretchFactor(1, 1)  # Graphs can expand horizontally
        main_layout.addWidget(self.main_splitter)

        # Apply centralized styling
        self.setStyleSheet(self.color_scheme.styles.generate_system_monitor_style())
        self._refresh_embedded_content_height()

        # Load PyQtGraph asynchronously
        self._load_pyqtgraph_async()

    def _create_left_side_with_vsplit(self) -> QWidget:
        """Create left side with VSPLIT: System Info on top, buttons on bottom."""
        self.left_splitter = QSplitter(Qt.Orientation.Vertical)

        # Top: System info panel
        self.info_widget = self.create_info_panel()
        self.left_splitter.addWidget(self.info_widget)

        # Bottom: Button panel - store reference for API access
        self.button_panel = self._create_button_panel()
        self.left_splitter.addWidget(self.button_panel)

        # Set sizes: fixed sizes - don't expand
        self.left_splitter.setSizes([200, 80])
        self.left_splitter.setStretchFactor(0, 0)  # Info doesn't expand
        self.left_splitter.setStretchFactor(1, 0)  # Buttons don't expand

        return self.left_splitter

    def _create_button_panel(self) -> QWidget:
        """Create button panel using reusable ButtonPanel component."""
        panel = ButtonPanel(
            button_configs=self._button_configs,
            on_action=self.handle_button_action,
            color_scheme=self.color_scheme,
            grid_columns=self.BUTTON_GRID_COLUMNS,
            parent=self
        )
        # Prevent panel from expanding vertically
        panel.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        return panel
    
    def handle_button_action(self, action_id: str) -> None:
        """Handle button actions declaratively."""
        self._action_executors[action_id]()
    
        # The persistent monitor updates automatically, but we could add
        # immediate refresh logic here if needed

    def create_info_panel(self) -> QWidget:
        """Create a system information panel matching AbstractManagerWidget styling."""
        panel = QWidget()
        panel.setObjectName("info_panel")
        panel.setMinimumSize(1, 1)  # Allow to shrink to minimum

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Two-column grid layout with tighter spacing
        # Grid has 5 columns: [Label1, Value1, Spacer, Label2, Value2]
        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(8)
        info_grid.setVerticalSpacing(10)
        info_grid.setColumnStretch(1, 0)  # Left value column - no stretch
        info_grid.setColumnMinimumWidth(2, 15)  # Minimal spacer between columns
        info_grid.setColumnStretch(4, 0)  # Right value column - no stretch

        # Left column - CPU and RAM info (shorter labels)
        self.cpu_cores_label = self.create_info_row("Cores:", "—")
        self.cpu_freq_label = self.create_info_row("Freq:", "—")
        self.ram_total_label = self.create_info_row("RAM:", "—")
        self.ram_used_label = self.create_info_row("Used:", "—")

        info_grid.addWidget(self.cpu_cores_label[0], 0, 0)
        info_grid.addWidget(self.cpu_cores_label[1], 0, 1)
        info_grid.addWidget(self.cpu_freq_label[0], 1, 0)
        info_grid.addWidget(self.cpu_freq_label[1], 1, 1)
        info_grid.addWidget(self.ram_total_label[0], 2, 0)
        info_grid.addWidget(self.ram_total_label[1], 2, 1)
        info_grid.addWidget(self.ram_used_label[0], 3, 0)
        info_grid.addWidget(self.ram_used_label[1], 3, 1)

        # Right column - GPU info (will be hidden if no GPU)
        self.gpu_name_label = self.create_info_row("GPU:", "—")
        self.gpu_temp_label = self.create_info_row("Temp:", "—")
        self.vram_label = self.create_info_row("VRAM:", "—")

        info_grid.addWidget(self.gpu_name_label[0], 0, 3)
        info_grid.addWidget(self.gpu_name_label[1], 0, 4)
        info_grid.addWidget(self.gpu_temp_label[0], 1, 3)
        info_grid.addWidget(self.gpu_temp_label[1], 1, 4)
        info_grid.addWidget(self.vram_label[0], 2, 3)
        info_grid.addWidget(self.vram_label[1], 2, 4)

        layout.addLayout(info_grid)
        # No stretch - panel takes only needed space

        # Schedule initial font size update after panel is shown
        QTimer.singleShot(100, self._update_font_sizes_from_panel)

        return panel

    def create_info_row(self, label_text: str, value_text: str) -> tuple:
        """Create a label-value pair for the info panel (font size set dynamically in resizeEvent)."""
        label = QLabel(label_text)
        label.setObjectName("info_label_key")

        value = QLabel(value_text)
        value.setObjectName("info_label_value")

        return (label, value)
    
    def create_pyqtgraph_section(self) -> QWidget:
        """
        Create PyQtGraph-based monitoring section with consolidated graphs.

        Returns:
            Widget containing consolidated PyQtGraph plots
        """
        widget = QWidget()
        main_layout = QVBoxLayout(widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(5)

        # Container for graphs that we can re-layout
        self.graph_container = QWidget()
        self.graph_layout = QGridLayout(self.graph_container)
        self.graph_layout.setSpacing(2)  # Minimal spacing between graphs
        self.graph_layout.setContentsMargins(0, 0, 0, 0)  # No margins

        # Configure PyQtGraph based on config settings
        pg.setConfigOption('background', self.color_scheme.to_hex(self.color_scheme.window_bg))
        pg.setConfigOption('foreground', 'white')

        # Create consolidated PyQtGraph plots with minimal size constraints
        self.cpu_gpu_plot = pg.PlotWidget(title="CPU/GPU Usage")
        self.ram_vram_plot = pg.PlotWidget(title="RAM/VRAM Usage")
        self._plot_opengl_enabled = self._configure_plot_acceleration()
        pg.setConfigOption('antialias', self._effective_plot_antialiasing())
        
        # Allow plots to shrink to very small size
        self.cpu_gpu_plot.setMinimumSize(1, 1)
        self.ram_vram_plot.setMinimumSize(1, 1)

        # Disable mouse interaction on plots
        self.cpu_gpu_plot.setMouseEnabled(x=False, y=False)
        self.ram_vram_plot.setMouseEnabled(x=False, y=False)
        self.cpu_gpu_plot.setMenuEnabled(False)
        self.ram_vram_plot.setMenuEnabled(False)

        # Store plot data items for efficient updates using configured colors and line width
        colors = self.monitor_config.colors
        line_width = self.monitor_config.line_width

        # CPU/GPU plot curves
        self.cpu_curve = self.cpu_gpu_plot.plot(
            pen=pg.mkPen(colors.cpu, width=line_width),
            name='CPU',
        )
        self.gpu_curve = self.cpu_gpu_plot.plot(
            pen=pg.mkPen(colors.gpu, width=line_width),
            name='GPU',
        )

        # RAM/VRAM plot curves
        self.ram_curve = self.ram_vram_plot.plot(
            pen=pg.mkPen(colors.ram, width=line_width),
            name='RAM',
        )
        self.vram_curve = self.ram_vram_plot.plot(
            pen=pg.mkPen(colors.vram, width=line_width),
            name='VRAM',
        )
        for curve in (
            self.cpu_curve,
            self.gpu_curve,
            self.ram_curve,
            self.vram_curve,
        ):
            self._configure_plot_curve(curve)

        # Style CPU/GPU plot - minimal padding
        history = float(self.monitor_config.history_duration_seconds)
        self.cpu_gpu_plot.setBackground(self.color_scheme.to_hex(self.color_scheme.panel_bg))
        self.cpu_gpu_plot.setYRange(0, 100)
        self._apply_plot_grid(self.cpu_gpu_plot)
        # Disable auto-ranging so manual panning works reliably
        _cpu_vb = self.cpu_gpu_plot.getPlotItem().getViewBox()
        _cpu_vb.setAutoPan(x=False, y=False)
        _cpu_vb.disableAutoRange()

        self._configure_compact_plot_layout(self.cpu_gpu_plot)

        # Style RAM/VRAM plot - minimal padding
        self.ram_vram_plot.setBackground(self.color_scheme.to_hex(self.color_scheme.panel_bg))
        self.ram_vram_plot.setYRange(0, 100)
        self._apply_plot_grid(self.ram_vram_plot)
        # Disable auto-ranging so manual panning works reliably
        _ram_vb = self.ram_vram_plot.getPlotItem().getViewBox()
        _ram_vb.setAutoPan(x=False, y=False)
        _ram_vb.disableAutoRange()

        self._configure_compact_plot_layout(self.ram_vram_plot)
        self._apply_fixed_plot_ranges(history)

        # Add plots to grid layout (side-by-side by default)
        self._update_graph_layout()

        # No stretch - let container take minimum size
        main_layout.addWidget(self.graph_container, 0)

        return widget

    @classmethod
    def _configure_compact_plot_layout(cls, plot) -> None:
        """Remove plot chrome while preserving readable y-axis values."""

        plot.setContentsMargins(0, 0, 0, 0)
        plot_item = plot.getPlotItem()
        plot_item.setContentsMargins(0, 0, 0, 0)
        plot_item.layout.setContentsMargins(0, 0, 0, 0)
        plot_item.layout.setHorizontalSpacing(0)
        plot_item.layout.setVerticalSpacing(0)
        plot_item.hideButtons()

        left_axis = plot.getAxis('left')
        left_axis.setTextPen('white')
        left_axis.setStyle(tickLength=-3, tickTextOffset=2)
        left_axis.setWidth(cls.PLOT_LEFT_AXIS_WIDTH)

        bottom_axis = plot.getAxis('bottom')
        bottom_axis.setHeight(0)
        bottom_axis.setStyle(showValues=False)
        plot.getViewBox().setDefaultPadding(0)

    def _apply_plot_grid(self, plot) -> None:
        """Apply the declared grid policy to one plot."""

        plot.showGrid(
            x=self.monitor_config.show_grid,
            y=self.monitor_config.show_grid,
            alpha=0.3,
        )

    def _configure_plot_acceleration(self) -> bool:
        """Enable pyqtgraph's OpenGL curve path for monitor plots when available."""
        if not self.monitor_config.use_opengl:
            pg.setConfigOption('enableExperimental', False)
            self._set_plot_opengl(False)
            return False

        try:
            pg.setConfigOption('enableExperimental', True)
            self._set_plot_opengl(True)
        except Exception as e:
            logger.debug("OpenGL plot acceleration unavailable, falling back to raster plots: %s", e)
            pg.setConfigOption('enableExperimental', False)
            self._set_plot_opengl(False)
            return False
        return True

    def _set_plot_opengl(self, enabled: bool):
        """Switch both monitor plot viewports to the requested rendering backend."""
        self.cpu_gpu_plot.useOpenGL(enabled)
        self.ram_vram_plot.useOpenGL(enabled)

    def _effective_plot_antialiasing(self) -> bool:
        """Use antialiasing on OpenGL plots; avoid expensive raster antialias fallback."""
        if self._plot_opengl_enabled:
            return bool(self.monitor_config.antialiasing)
        return bool(self.monitor_config.antialiasing and not self.monitor_config.use_opengl)

    def _configure_plot_curve(self, curve):
        """Enable cheap pyqtgraph rendering options when the installed version supports them."""
        try:
            curve.setData(antialias=self._effective_plot_antialiasing())
        except Exception:
            pass

        try:
            curve.setClipToView(True)
        except Exception:
            pass

        try:
            curve.setDownsampling(auto=True, method='peak')
        except TypeError:
            try:
                curve.setDownsampling(auto=True, mode='peak')
            except Exception:
                pass
        except Exception:
            pass

    def toggle_graph_layout(self):
        """Toggle between side-by-side and stacked graph layouts."""
        self._graph_layout_mode = self._graph_layout_mode.successor()
        self._update_graph_layout()
        self.layout_toggle_button.setText(self._graph_layout_mode.toggle_label)

    def _update_graph_layout(self):
        """Update the graph layout based on current mode."""
        # Remove all widgets from layout
        while self.graph_layout.count():
            item = self.graph_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        self._graph_layout_mode.arrange(
            self.graph_layout,
            (self.cpu_gpu_plot, self.ram_vram_plot),
        )

    def create_fallback_section(self) -> QWidget:
        """
        Create fallback text-based monitoring section.
        
        Returns:
            Widget containing text-based display
        """
        widget = QFrame()
        widget.setFrameStyle(QFrame.Shape.Box)
        widget.setStyleSheet(f"""
            QFrame {{
                background-color: {self.color_scheme.to_hex(self.color_scheme.panel_bg)};
                border: 1px solid {self.color_scheme.to_hex(self.color_scheme.border_color)};
                border-radius: 3px;
                padding: 10px;
            }}
        """)
        
        layout = QVBoxLayout(widget)
        
        self.fallback_label = QLabel("")
        self.fallback_label.setFont(QFont("Courier", 10))
        self.fallback_label.setStyleSheet(f"color: {self.color_scheme.to_hex(self.color_scheme.text_accent)};")
        layout.addWidget(self.fallback_label)
        
        return widget
    
    def setup_connections(self):
        """Setup signal/slot connections."""
        self.metrics_updated.connect(self.update_display)

        # Connect persistent monitor signals
        self.runtime.live.connect_signals(
            metrics_callback=self.on_metrics_updated,
            error_callback=self.on_metrics_error
        )
    
    def start_monitoring(self):
        """Start the persistent monitoring thread."""
        self.runtime.live.start_monitoring()
        logger.debug("System monitoring started")

    def stop_monitoring(self):
        """Stop the persistent monitoring thread."""
        self.runtime.live.stop_monitoring()
        logger.debug("System monitoring stopped")

    def cleanup(self):
        """Clean up widget resources."""
        try:
            logger.debug("Cleaning up SystemMonitorWidget...")

            # Stop monitoring first
            self.stop_monitoring()

            self._presentation_backend.cleanup(self)

            # Clear data
            self.runtime.history.reset_history()

            logger.debug("SystemMonitorWidget cleanup completed")

        except Exception as e:
            logger.warning(f"Error during SystemMonitorWidget cleanup: {e}")

    def _cleanup_pyqtgraph_presentation(self) -> None:
        """Release resources guaranteed by the PyQtGraph backend."""

        try:
            self.cpu_curve.clear()
            self.ram_curve.clear()
            self.gpu_curve.clear()
            self.vram_curve.clear()
            self.cpu_gpu_plot.close()
            self.ram_vram_plot.close()
        except Exception as error:
            logger.warning("Error cleaning up PyQtGraph plots: %s", error)
    
    def on_metrics_updated(self, metrics: SystemMetrics):
        """Handle metrics update from persistent monitor thread."""
        try:
            self.runtime.history.record_metrics(metrics, timestamp=time.time())

            self.metrics_updated.emit(metrics)

        except Exception as e:
            logger.warning(f"Failed to process metrics update: {e}")

    def on_metrics_error(self, error_message: str):
        """Handle metrics collection error."""
        logger.warning(f"Metrics collection failed: {error_message}")
        # Continue with cached/default metrics to keep UI responsive

    def update_display(self, metrics: SystemMetrics):
        """
        Update the display with new metrics.

        Args:
            metrics: Typed system metrics snapshot.
        """
        try:
            # Update system info
            self.update_system_info(metrics)

            self._presentation_backend.present(self, metrics)

        except Exception as e:
            logger.warning(f"Failed to update display: {e}")

    def _queue_pyqtgraph_plot_update(self, metrics: SystemMetrics) -> None:
        """Coalesce plot rendering with the shared visual-frame coordinator."""

        del metrics
        queue_visual_frame_callback(
            self,
            self.update_pyqtgraph_plots,
        )

    def _reset_plot_buffers(self):
        """Drop cached plot arrays/ranges after monitor history configuration changes."""
        self._history_length = 0
        self._history_x = None
        self._history_cpu = None
        self._history_ram = None
        self._history_gpu = None
        self._history_vram = None
        self._history_update_interval = None
        self._last_plot_history = None
        self._gpu_series_visible = False
        self._vram_series_visible = False
        try:
            for curve in (self.cpu_curve, self.gpu_curve, self.ram_curve, self.vram_curve):
                self._clear_curve(curve)
        except AttributeError:
            pass

    def update_pyqtgraph_plots(self):
        """Update consolidated PyQtGraph plot data at metrics cadence."""
        try:
            data_length = len(self.runtime.history.cpu_history)
            if data_length == 0:
                return

            update_interval = float(self.monitor_config.update_interval_seconds)
            history = float(self.monitor_config.history_duration_seconds)
            self._ensure_plot_buffers(data_length, update_interval)

            self._copy_history(self.runtime.history.cpu_history, self._history_cpu)
            self._copy_history(self.runtime.history.ram_history, self._history_ram)
            self._copy_history(self.runtime.history.gpu_history, self._history_gpu)
            self._copy_history(self.runtime.history.vram_history, self._history_vram)
            self._history_length = data_length

            if self._last_plot_history != history:
                self._apply_fixed_plot_ranges(history)

            x_view, cpu_view = self._plot_view(self._history_cpu)
            self._set_curve_data(self.cpu_curve, x_view, cpu_view)

            gpu_series_visible = self._series_has_signal(self._history_gpu)
            if gpu_series_visible:
                x_view, gpu_view = self._plot_view(self._history_gpu)
                self._set_curve_data(self.gpu_curve, x_view, gpu_view)
            elif self._gpu_series_visible:
                self._clear_curve(self.gpu_curve)
            self._gpu_series_visible = gpu_series_visible

            x_view, ram_view = self._plot_view(self._history_ram)
            self._set_curve_data(self.ram_curve, x_view, ram_view)

            vram_series_visible = self._series_has_signal(self._history_vram)
            if vram_series_visible:
                x_view, vram_view = self._plot_view(self._history_vram)
                self._set_curve_data(self.vram_curve, x_view, vram_view)
            elif self._vram_series_visible:
                self._clear_curve(self.vram_curve)
            self._vram_series_visible = vram_series_visible

        except Exception as e:
            logger.warning(f"Failed to update PyQtGraph plots: {e}")

    def _ensure_plot_buffers(self, data_length: int, update_interval: float):
        """Create or resize persistent NumPy buffers used by plot updates."""
        import numpy as _np

        if self._history_x is None or self._history_x.shape[0] != data_length:
            self._history_x = _np.zeros(data_length, dtype=_np.float64)
            self._history_cpu = _np.zeros(data_length, dtype=_np.float32)
            self._history_ram = _np.zeros(data_length, dtype=_np.float32)
            self._history_gpu = _np.zeros(data_length, dtype=_np.float32)
            self._history_vram = _np.zeros(data_length, dtype=_np.float32)
            self._history_update_interval = None

        if self._history_update_interval != update_interval:
            self._history_x[:] = (_np.arange(data_length, dtype=_np.float64) - (data_length - 1)) * update_interval
            self._history_update_interval = update_interval

    def _copy_history(self, source, target):
        """Copy a metric deque into an existing NumPy array."""
        for index, value in enumerate(source):
            try:
                target[index] = float(value)
            except (TypeError, ValueError):
                target[index] = 0.0

    def _series_has_signal(self, series) -> bool:
        """Return True when an optional metric has non-zero data."""
        try:
            return bool(series.any())
        except Exception:
            return False

    def _apply_fixed_plot_ranges(self, history: Optional[float] = None):
        """Set the fixed relative x-axis window for both plots."""
        history = float(history if history is not None else self.monitor_config.history_duration_seconds)
        try:
            self.cpu_gpu_plot.setXRange(-history, 0.0, padding=0)
            self.ram_vram_plot.setXRange(-history, 0.0, padding=0)
            self._last_plot_history = history
        except Exception:
            pass

    def _plot_sample_stride(self, data_length: int) -> int:
        """Return a stride that bounds pathological histories without degrading normal plots."""
        point_budget = max(2, int(self._plot_point_budget))
        if data_length <= point_budget:
            return 1
        return max(1, (data_length + point_budget - 1) // point_budget)

    def _plot_view(self, series):
        """Return x/y views trimmed to the point budget while preserving the newest sample."""
        stride = self._plot_sample_stride(self._history_length)
        if stride <= 1:
            return self._history_x, series

        start = (self._history_length - 1) % stride
        return self._history_x[start::stride], series[start::stride]

    def _set_curve_data(self, curve, x, y):
        try:
            curve.setData(x, y, skipFiniteCheck=True)
        except TypeError:
            curve.setData(x, y)

    def _clear_curve(self, curve):
        try:
            curve.setData([], [], skipFiniteCheck=True)
        except TypeError:
            curve.setData([], [])
    
    def update_fallback_display(self, metrics: SystemMetrics):
        """
        Update fallback text display.
        
        Args:
            metrics: Typed system metrics snapshot.
        """
        try:
            display_text = f"""
┌─────────────────────────────────────────────────────────────────┐
│ CPU:  {self.create_text_bar(metrics.cpu.cpu_percent)} {metrics.cpu.cpu_percent:5.1f}%
│ RAM:  {self.create_text_bar(metrics.memory.ram_percent)} {metrics.memory.ram_percent:5.1f}% ({metrics.memory.ram_used_gb:.1f}/{metrics.memory.ram_total_gb:.1f}GB)
│ GPU:  {self.create_text_bar(metrics.gpu.gpu_percent)} {metrics.gpu.gpu_percent:5.1f}%
│ VRAM: {self.create_text_bar(metrics.gpu.vram_percent)} {metrics.gpu.vram_percent:5.1f}%
└─────────────────────────────────────────────────────────────────┘
"""
            self.fallback_label.setText(display_text)
            
        except Exception as e:
            logger.warning(f"Failed to update fallback display: {e}")
    
    def update_system_info(self, metrics: SystemMetrics):
        """
        Update system information display.

        Args:
            metrics: Typed system metrics snapshot.
        """
        try:
            self.cpu_cores_label[1].setText(str(metrics.cpu.cpu_cores))
            self.cpu_freq_label[1].setText(f"{metrics.cpu.cpu_freq_mhz:.0f} MHz")

            # Update RAM info
            self.ram_total_label[1].setText(
                f"{metrics.memory.ram_total_gb:.1f} GB"
            )
            self.ram_used_label[1].setText(
                f"{metrics.memory.ram_used_gb:.1f} GB"
            )

            # Update GPU info if available
            gpu_name = metrics.gpu.gpu_name
            if len(gpu_name) > 35:
                gpu_name = gpu_name[:32] + '...'

            self.gpu_name_label[1].setText(gpu_name)
            self.gpu_temp_label[1].setText(f"{metrics.gpu.gpu_temp}°C")
            self.vram_label[1].setText(
                f"{metrics.gpu.vram_used_mb:.0f} / "
                f"{metrics.gpu.vram_total_mb:.0f} MB"
            )

            self.gpu_name_label[0].show()
            self.gpu_name_label[1].show()
            self.gpu_temp_label[0].show()
            self.gpu_temp_label[1].show()
            self.vram_label[0].show()
            self.vram_label[1].show()

        except Exception as e:
            logger.warning(f"Failed to update system info: {e}")
    
    def create_text_bar(self, percent: float) -> str:
        """
        Create a text-based progress bar.
        
        Args:
            percent: Percentage value (0-100)
            
        Returns:
            Text progress bar
        """
        bar_length = 20
        filled = int(bar_length * percent / 100)
        bar = '█' * filled + '░' * (bar_length - filled)
        return f"[{bar}]"
    
    def get_ascii_header(self) -> str:
        """
        Get ASCII art header.
        
        Returns:
            ASCII art header string
        """
        return """
 ██████╗ ██████╗ ███████╗███╗   ██╗██╗  ██╗ ██████╗███████╗
██╔═══██╗██╔══██╗██╔════╝████╗  ██║██║  ██║██╔════╝██╔════╝
██║   ██║██████╔╝█████╗  ██╔██╗ ██║███████║██║     ███████╗
██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║██╔══██║██║     ╚════██║
╚██████╔╝██║     ███████╗██║ ╚████║██║  ██║╚██████╗███████║
 ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝ ╚═════╝╚══════╝
        """
    
    def set_update_interval(self, interval_ms: int):
        """
        Set the update interval for monitoring.

        Args:
            interval_ms: Update interval in milliseconds
        """
        interval_seconds = interval_ms / 1000.0
        self.runtime.live.set_update_interval(interval_seconds)

    def update_config(self, new_config: PerformanceMonitorConfig):
        """
        Update the widget configuration and apply changes.

        Args:
            new_config: New configuration to apply
        """
        old_monitor_config = self.monitor_config
        old_sampler_config = old_monitor_config.sampler_config
        self.monitor_config = new_config
        new_sampler_config = new_config.sampler_config

        # Rebuild only when the configuration's derived sampling behavior changes.
        needs_monitor_restart = (
            old_monitor_config.update_interval_seconds
            != new_config.update_interval_seconds
            or old_monitor_config.calculated_max_data_points
            != new_config.calculated_max_data_points
            or old_sampler_config != new_sampler_config
        )

        if needs_monitor_restart:

            logger.info(
                "Updating performance monitor: %.2f FPS, %.2fs history",
                self.monitor_config.update_fps,
                self.monitor_config.history_duration_seconds,
            )

            # Stop current monitoring
            self.stop_monitoring()

            self.runtime = SystemMonitorRuntime.from_config(self.monitor_config)
            self._reset_plot_buffers()
            self._apply_fixed_plot_ranges()

            # Reconnect signals
            self.runtime.live.connect_signals(
                metrics_callback=self.on_metrics_updated,
                error_callback=self.on_metrics_error
            )

            # Restart monitoring
            self.start_monitoring()

        # Plot presentation is cheap and idempotent. Applying the complete nominal
        # config avoids a second field-dispatch table and also handles updates made
        # before the asynchronous plot widgets are ready.
        self._update_plot_appearance()

        logger.debug("Performance monitor configuration updated")

    def _update_plot_appearance(self):
        """Update plot appearance based on current configuration."""
        if not all(
            hasattr(self, attribute)
            for attribute in (
                "cpu_gpu_plot",
                "ram_vram_plot",
                "cpu_curve",
                "ram_curve",
                "gpu_curve",
                "vram_curve",
            )
        ):
            return

        colors = self.monitor_config.colors
        line_width = self.monitor_config.line_width

        self._plot_opengl_enabled = self._configure_plot_acceleration()
        pg.setConfigOption("antialias", self._effective_plot_antialiasing())

        # Update curve pens
        self.cpu_curve.setPen(pg.mkPen(colors.cpu, width=line_width))
        self.ram_curve.setPen(pg.mkPen(colors.ram, width=line_width))
        self.gpu_curve.setPen(pg.mkPen(colors.gpu, width=line_width))
        self.vram_curve.setPen(pg.mkPen(colors.vram, width=line_width))
        for curve in (
            self.cpu_curve,
            self.gpu_curve,
            self.ram_curve,
            self.vram_curve,
        ):
            self._configure_plot_curve(curve)

        # Update plot grid for consolidated plots (don't change X range here - let update_pyqtgraph_plots handle it)
        plots = [self.cpu_gpu_plot, self.ram_vram_plot]
        for plot in plots:
            self._apply_plot_grid(plot)
        self._apply_fixed_plot_ranges()
