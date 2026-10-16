from __future__ import annotations

import logging
import time

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QStatusBar, QVBoxLayout, QWidget,
)

from board_selector import BoardSelector
from color_panel import ColorPanel
from color_scheme import ColorScheme, get_stylesheet
from demo_source import demo_values
from plot_widgets import ResistancePlot
from protocol_Reshub import (
    AcquisitionLoop, DEVICE_PROFILES, MAX_CHANNELS, Sample, SerialResHub,
    StreamingAcquisitionLoop,
)
from settings_manager import SETTINGS_PATH, load_settings, save_settings
from units import GREEK_OMEGA, NAN_TEXT, OVERLOAD_TEXT, format_resistance, to_ohms


log = logging.getLogger(__name__)
audit_log = logging.getLogger("audit.user")

CHANNEL_COLUMNS = 4     # check boxes per row in the Acquisition box
METRIC_COLUMNS = 4      # metric cards per row above the plot
WORKER_JOIN_TIMEOUT_S = 2.0   # how long a stopping acquisition thread may take


class Bridge(QObject):
    """Queued hand-over from worker threads to the GUI thread."""
    sample = pyqtSignal(object)
    batch = pyqtSignal(object)
    error = pyqtSignal(object)
    log_line = pyqtSignal(str)


class QtLogHandler(logging.Handler):
    """Forward log records to the GUI thread through a signal.

    Worker threads log too, and QPlainTextEdit must only be touched from the
    GUI thread, so the handler never calls widget methods directly.
    """

    def __init__(self, emit_line):
        super().__init__(logging.INFO)
        self._emit_line = emit_line

    def emit(self, record):
        try:
            self._emit_line(self.format(record))
        except Exception:
            # Never let logging break the caller: this handler is invoked from
            # worker threads, where a raise looks like an acquisition failure.
            self.handleError(record)


class MainWindow(QMainWindow):
    def __init__(self, demo: bool = False):
        super().__init__()
        self.demo = demo
        self.settings = load_settings()
        self.device = None
        self.worker = None
        # channel index -> full-scale resistance in ohms, read from the device
        # on connect; an empty map means every reading is shown as a number.
        self.full_scales: dict[int, float] = {}
        self.detected_model = ""
        self.bridge = Bridge()
        self.bridge.sample.connect(self._on_sample)
        self.bridge.batch.connect(self._on_batch)
        self.bridge.error.connect(self._on_error)
        self._palette_visible = True
        self._demo_counter = 0
        self._current_model = None
        self._loading = False
        self._log_handler = None
        self.setWindowTitle("ResHub — Resistance Acquisition Console")
        self.resize(1440, 900)
        self.setMinimumSize(1050, 680)
        self._build_ui()
        QApplication.instance().setStyleSheet(get_stylesheet())
        self.plot.refresh_colors()
        self._connect_signals()
        self.refresh_ports()
        self._apply_settings()
        self._install_ui_logging()
        self._demo_timer = QTimer(self)
        self._demo_timer.timeout.connect(self._demo_tick)
        if demo:
            self._start_demo()

    # ── construction ────────────────────────────────────────────────
    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 12, 12, 8)
        outer.setSpacing(10)
        header = QFrame(objectName="header")
        hl = QHBoxLayout(header)
        titles = QVBoxLayout()
        eyebrow = QLabel("USB INSTRUMENTATION / RESISTANCE")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("ResHub Acquisition Console")
        title.setObjectName("title")
        titles.addWidget(eyebrow)
        titles.addWidget(title)
        hl.addLayout(titles)
        hl.addStretch()
        self.connection_badge = QLabel("●  DISCONNECTED")
        self.connection_badge.setObjectName("eyebrow")
        hl.addWidget(self.connection_badge)
        outer.addWidget(header)

        content = QHBoxLayout()
        content.setSpacing(10)
        outer.addLayout(content, 1)
        content.addWidget(self._build_controls())
        content.addLayout(self._build_center(), 1)
        self.palette_toggle = QPushButton("▶")
        self.palette_toggle.setFixedWidth(18)
        self.palette_toggle.setToolTip("Hide color palette")
        content.addWidget(self.palette_toggle)
        self.color_panel = ColorPanel()
        content.addWidget(self.color_panel)
        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel("Ready")
        self.rate_label = QLabel("Target 0.0 Hz   /   Actual 0.0 Hz")
        status.addWidget(self.status_label, 1)
        status.addPermanentWidget(self.rate_label)

    def _build_controls(self) -> QWidget:
        controls = QWidget()
        controls.setFixedWidth(310)
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(0, 0, 0, 0)

        board_box = QGroupBox("Board")
        bl = QVBoxLayout(board_box)
        self.model = BoardSelector(DEVICE_PROFILES)
        bl.addWidget(self.model)
        cl.addWidget(board_box)

        device_box = QGroupBox("Device")
        df = QFormLayout(device_box)
        self.port = QComboBox()
        self.refresh_btn = QPushButton("Refresh")
        port_row = QHBoxLayout()
        port_row.addWidget(self.port, 1)
        port_row.addWidget(self.refresh_btn)
        self.baud = QComboBox()
        self.baud.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("primary")
        df.addRow("USB port", port_row)
        df.addRow("Baud", self.baud)
        df.addRow(self.connect_btn)
        cl.addWidget(device_box)

        acq_box = QGroupBox("Acquisition")
        af = QFormLayout(acq_box)
        self.rate = QDoubleSpinBox()
        self.rate.setRange(0.1, 2000)
        self.rate.setDecimals(1)
        self.rate.setSuffix(" Hz")
        self.window_spin = QDoubleSpinBox()
        self.window_spin.setRange(1, 3600)
        self.window_spin.setSuffix(" s")
        self.channel_checks = [QCheckBox(f"CH{i}") for i in range(MAX_CHANNELS)]
        channel_grid = QGridLayout()
        for i, checkbox in enumerate(self.channel_checks):
            channel_grid.addWidget(checkbox, i // CHANNEL_COLUMNS, i % CHANNEL_COLUMNS)
            checkbox.toggled.connect(self._channel_toggled)
        self.apply_btn = QPushButton("Save settings")
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        actions = QHBoxLayout()
        actions.addWidget(self.start_btn)
        actions.addWidget(self.stop_btn)
        af.addRow("Sample rate", self.rate)
        af.addRow("Time window", self.window_spin)
        af.addRow("Channels", channel_grid)
        af.addRow(self.apply_btn)
        af.addRow(actions)
        cl.addWidget(acq_box)

        self.device_note = QLabel("Device ceiling and USB achieved rate are shown live.")
        self.device_note.setObjectName("muted")
        self.device_note.setWordWrap(True)
        cl.addWidget(self.device_note)
        cl.addStretch()
        return controls

    def _build_center(self) -> QVBoxLayout:
        center = QVBoxLayout()
        grid = QGridLayout()
        grid.setSpacing(8)
        self.metric_labels = []
        self.metric_cards = []
        for i in range(MAX_CHANNELS):
            card = QFrame(objectName="metricCard")
            card_layout = QVBoxLayout(card)
            label = QLabel(f"CH{i}  RESISTANCE")
            label.setObjectName("muted")
            value = QLabel(NAN_TEXT)
            value.setObjectName("metric")
            card_layout.addWidget(label)
            card_layout.addWidget(value)
            grid.addWidget(card, i // METRIC_COLUMNS, i % METRIC_COLUMNS)
            self.metric_cards.append(card)
            self.metric_labels.append(value)
        host = QWidget()
        host.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMaximumHeight(190)
        scroll.setWidget(host)
        center.addWidget(scroll)
        self.plot = ResistancePlot(4)
        center.addWidget(self.plot, 1)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setFixedHeight(125)
        center.addWidget(self.log_view)
        return center

    def _connect_signals(self):
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.connect_btn.clicked.connect(self.toggle_connection)
        self.model.currentTextChanged.connect(self._model_changed)
        self.rate.editingFinished.connect(self._snap_streaming_rate)
        self.apply_btn.clicked.connect(self.apply_device_settings)
        self.start_btn.clicked.connect(self.start_acquisition)
        self.stop_btn.clicked.connect(self.stop_acquisition)
        self.palette_toggle.clicked.connect(self._toggle_palette)
        self.color_panel.color_changed.connect(self._color_changed)
        self.color_panel.channel_changed.connect(self._channel_color_changed)
        self.color_panel.reset_requested.connect(self.color_panel.reset)
        self.bridge.log_line.connect(self.log_view.appendPlainText)

    def _apply_settings(self):
        self._loading = True
        try:
            self.model.blockSignals(True)
            self.model.setCurrentText(self.settings["model"])
            self.model.blockSignals(False)
            self._current_model = None
            self.baud.setCurrentText(str(self.settings["baudrate"]))
            self.rate.setValue(self.settings["sample_rate_hz"])
            self.window_spin.setValue(self.settings["window_seconds"])
            for role, value in self.settings.get("colors", {}).items():
                ColorScheme.set_color(role, value)
            for index, value in enumerate(self.settings.get("channel_colors", [])):
                if value:
                    ColorScheme.set_channel_color(index, value)
            self.color_panel.sync()
            self._palette_visible = self.settings.get("palette_visible", True)
            self.color_panel.setVisible(self._palette_visible)
            self.palette_toggle.setText("▶" if self._palette_visible else "◀")
            QApplication.instance().setStyleSheet(get_stylesheet())
            self.plot.refresh_colors()
            self._model_changed(self.model.currentText())
        finally:
            self._loading = False

    def _install_ui_logging(self):
        self._log_handler = QtLogHandler(self.bridge.log_line.emit)
        self._log_handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(self._log_handler)

    # ── ports and board selection ───────────────────────────────────
    def refresh_ports(self):
        current = self.port.currentData()
        self.port.clear()
        ports = SerialResHub.available_ports()
        ports.sort(key=lambda item: (
            0 if "CH340" in item[1].upper() else 1 if "USB" in item[1].upper() else 2,
            item[0],
        ))
        for device, description in ports:
            self.port.addItem(f"{device} — {description}", device)
        if self.demo and self.port.count() == 0:
            self.port.addItem("DEMO — simulated device", "DEMO")
        index = self.port.findData(current)
        if index >= 0:
            self.port.setCurrentIndex(index)
        log.info("[transport=serial][addr=scan] Discovery completed: ports=%d", self.port.count())

    def _profile(self):
        return DEVICE_PROFILES[self.model.currentText()]

    def _remember_board_prefs(self, model: str) -> None:
        """Keep each board's own sample rate and channel selection."""
        if model not in DEVICE_PROFILES:
            return
        self.settings.setdefault("board_prefs", {})[model] = {
            "sample_rate_hz": self.rate.value(),
            "channels": list(self._active_channels()),
        }

    def _snap_rate(self, profile) -> None:
        if not profile.sample_rate_modes:
            return
        rates = tuple(rate for rate, _ in profile.sample_rate_modes)
        if self.rate.value() not in rates:
            self.rate.setValue(min(rates, key=lambda rate: abs(rate - self.rate.value())))

    def _model_changed(self, model):
        profile = DEVICE_PROFILES[model]
        previous, self._current_model = self._current_model, model
        if previous and previous != model:
            self._remember_board_prefs(previous)
        prefs = self.settings.get("board_prefs", {}).get(model, {})
        was_loading, self._loading = self._loading, True
        try:
            self.rate.setMaximum(profile.max_sample_rate_hz)
            self.rate.setDecimals(0 if profile.streaming else 1)
            self.rate.setSingleStep(1 if profile.streaming else 0.1)
            if "sample_rate_hz" in prefs:
                self.rate.setValue(prefs["sample_rate_hz"])
            self._snap_rate(profile)
            if profile.sample_rate_modes:
                choices = ", ".join(f"{rate:g}" for rate, _ in profile.sample_rate_modes)
                note = (
                    f"{profile.model}: continuous USB streaming, maximum {profile.max_sample_rate_hz:g} Hz.\n"
                    f"Available rates: {choices} Hz."
                )
            else:
                note = (
                    f"{profile.model}: device ceiling {profile.max_sample_rate_hz:g} Hz.\n"
                    "USB request rate is measured live."
                )
            if profile.note:
                note += f"\n{profile.note}"
            self.device_note.setText(note)
            saved = prefs.get("channels")
            for index, checkbox in enumerate(self.channel_checks):
                checkbox.setVisible(index < profile.channels)
                checkbox.setChecked(index < profile.channels if saved is None else index in saved)
            for index, card in enumerate(self.metric_cards):
                card.setVisible(index < profile.channels)
            self.plot.set_channels(profile.channels, self._active_channels())
        finally:
            self._loading = was_loading
        if not was_loading:
            self._save_settings()

    def _channel_toggled(self, _checked):
        if self._loading:
            return
        self.plot.set_channels(self._profile().channels, self._active_channels())
        self._save_settings()

    def _toggle_palette(self):
        self._palette_visible = not self._palette_visible
        self.color_panel.setVisible(self._palette_visible)
        self.palette_toggle.setText("▶" if self._palette_visible else "◀")
        self.palette_toggle.setToolTip("Hide color palette" if self._palette_visible else "Show color palette")
        self._save_settings()

    def _snap_streaming_rate(self):
        self._snap_rate(self._profile())

    def _color_changed(self, role, value):
        if ColorScheme.set_color(role, value):
            QApplication.instance().setStyleSheet(get_stylesheet())
            self.plot.refresh_colors()
            audit_log.info(
                "USER_ACTION | user=local-ui | action=palette_change | resource=%s | new=%s | result=SUCCESS",
                role, value,
            )
            self._save_settings()

    def _channel_color_changed(self, index, value):
        if ColorScheme.set_channel_color(index, value):
            self.plot.refresh_colors()
            self._save_settings()

    # ── connection and acquisition ──────────────────────────────────
    def toggle_connection(self):
        if self.demo:
            return
        if self.device and self.device.is_open:
            if not self.stop_acquisition():
                return                      # do not close the port under a live worker
            self.device.close()
            self.device = None
            self.full_scales = {}
            self.detected_model = ""
            self.connect_btn.setText("Connect")
            self.connection_badge.setText("●  DISCONNECTED")
            return
        port = self.port.currentData()
        if not port:
            QMessageBox.warning(self, "No device", "No USB serial port was found.")
            return
        try:
            self.device = SerialResHub(port, int(self.baud.currentText()))
            self.device.open()
            detected = self.device.identify()
            if detected in DEVICE_PROFILES:
                self.model.setCurrentText(detected)
                self.device.validate_configuration(DEVICE_PROFILES[detected])
            else:
                log.warning("Connected device model is not in the local profile list: %s", detected)
            self.detected_model = detected
            self.full_scales = self.device.query_channel_ranges()
            if self.full_scales:
                log.info("Readings that reach a channel's full scale will be shown as %s", OVERLOAD_TEXT)
            self.connect_btn.setText("Disconnect")
            self.connection_badge.setText("●  CONNECTED")
            self.status_label.setText(f"Connected: {detected} on {port}")
            audit_log.info("USER_ACTION | user=local-ui | action=connect | resource=%s | result=SUCCESS", port)
        except Exception as exc:
            if self.device:
                self.device.close()
            self.device = None
            self.full_scales = {}
            self.detected_model = ""
            self.connect_btn.setText("Connect")
            self.connection_badge.setText("●  DISCONNECTED")
            self._on_error(exc)

    def apply_device_settings(self):
        self._save_settings()
        log.info("Settings saved (target=%.1f Hz); device will be configured on Start", self.rate.value())
        self.status_label.setText("Settings saved — click Start to apply and acquire")

    def start_acquisition(self):
        if self.worker and self.worker.is_alive():
            return
        if self.demo:
            self._start_demo()
            return
        if not self.device or not self.device.is_open:
            QMessageBox.information(self, "Not connected", "Connect a device first.")
            return
        active = self._active_channels()
        if not active:
            QMessageBox.warning(self, "No channels", "Enable at least one channel.")
            return
        profile = self._profile()
        if self.detected_model and self.detected_model != profile.model:
            # Wrong channel count means every streamed frame is rejected.
            log.warning(
                "%s is connected but the %s profile is selected; frames may have the wrong "
                "channel count", self.detected_model, profile.model,
            )
        if profile.experimental:
            log.warning(
                "%s profile is untested on hardware; verify readings against a reference resistor",
                profile.model,
            )
        try:
            self.device.configure(profile, self.rate.value(), active)
        except Exception as exc:
            self._on_error(exc)
            return
        self.plot.clear()
        self.plot.set_channels(profile.channels, active)
        for label in self.metric_labels:
            label.setText(NAN_TEXT)
        if profile.streaming:
            self.worker = StreamingAcquisitionLoop(
                self.device, profile, self.rate.value(), active,
                self.bridge.batch.emit, self.bridge.error.emit,
            )
        else:
            self.worker = AcquisitionLoop(
                self.device, self.rate.value(), active,
                self.bridge.sample.emit, self.bridge.error.emit,
            )
        self.worker.start()
        self._set_acquisition_controls(False)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.status_label.setText("Acquiring")

    def stop_acquisition(self) -> bool:
        """Stop the worker; False when it would not stop and the port must stay open."""
        if self.demo:
            self._demo_timer.stop()
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.stop()
            worker.join(timeout=WORKER_JOIN_TIMEOUT_S)
            if worker.is_alive():
                # Keep it assigned: closing the port under a live reader wedges
                # the driver, and a second loop would fight it for the device lock.
                self.worker = worker
                log.error("Acquisition thread did not stop within %.1f s", WORKER_JOIN_TIMEOUT_S)
                self.status_label.setText("Acquisition thread did not stop — restart the application")
                return False
        self._set_acquisition_controls(True)
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("Stopped")
        return True

    def _set_acquisition_controls(self, enabled: bool):
        for widget in (self.port, self.refresh_btn, self.model, self.baud, self.connect_btn, self.rate, self.apply_btn):
            widget.setEnabled(enabled)
        for checkbox in self.channel_checks:
            checkbox.setEnabled(enabled)

    def _active_channels(self):
        return tuple(
            index for index, checkbox in enumerate(self.channel_checks)
            if checkbox.isVisibleTo(self) and checkbox.isChecked()
        )

    # ── data ────────────────────────────────────────────────────────
    def _on_sample(self, sample: Sample):
        values_ohms = tuple(
            to_ohms(value, sample.units[index] if index < len(sample.units) else GREEK_OMEGA)
            for index, value in enumerate(sample.values)
        )
        self.plot.append(sample.monotonic_s, values_ohms, self.window_spin.value())
        for index, value in enumerate(values_ohms):
            self.metric_labels[index].setText(format_resistance(value, self.full_scales.get(index)))
        actual = self.worker.actual_hz if self.worker else self.rate.value()
        self.rate_label.setText(f"Target {self.rate.value():.1f} Hz   /   Actual {actual:.1f} Hz")

    def _on_batch(self, samples):
        if not samples:
            return
        self.plot.append_batch(
            tuple((sample.monotonic_s, sample.values) for sample in samples),
            self.window_spin.value(),
        )
        latest = samples[-1]
        for index, value in enumerate(latest.values):
            self.metric_labels[index].setText(format_resistance(value, self.full_scales.get(index)))
        actual = self.worker.actual_hz if self.worker else 0.0
        count = self.worker.samples if self.worker else 0
        bad = getattr(self.worker, "bad_frames", 0) if self.worker else 0
        self.rate_label.setText(
            f"Target {self.rate.value():.1f} Hz   /   Actual {actual:.1f} Hz   /   "
            f"Samples {count:,}   /   Bad {bad:,}"
        )

    def _on_error(self, exc):
        log.error("Acquisition operation failed: %s", exc)
        if self.stop_acquisition():
            self.status_label.setText(f"Error: {exc}")
        # When the thread refused to stop, stop_acquisition() has already put the
        # actionable "restart the application" message on screen; keep it.

    def _start_demo(self):
        self.connection_badge.setText("●  DEMO STREAM")
        self.status_label.setText("Acquiring simulated resistance")
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.plot.clear()
        self.plot.set_channels(self._profile().channels, self._active_channels())
        self._demo_timer.start(max(16, round(1000 / min(self.rate.value(), 60))))
        log.info("Acquisition started (mode=demo, target=%.1f Hz, channels=%d)", self.rate.value(), self._profile().channels)

    def _demo_tick(self):
        self._demo_counter += 1
        active = set(self._active_channels())
        raw = demo_values(self._demo_counter, self._profile().channels)
        values = tuple(value if index in active else float("nan") for index, value in enumerate(raw))
        self._on_sample(Sample(time.monotonic(), values, tuple(GREEK_OMEGA for _ in values)))

    # ── persistence and lifecycle ───────────────────────────────────
    def _save_settings(self):
        if self._loading:
            return
        self._remember_board_prefs(self.model.currentText())
        self.settings.update(
            model=self.model.currentText(), baudrate=int(self.baud.currentText()),
            sample_rate_hz=self.rate.value(), window_seconds=self.window_spin.value(),
            colors={role: getattr(ColorScheme, role) for role in ("TEXT", "LIGHT", "DARK", "LINE", "ACCENT", "GRID")},
            channel_colors=list(ColorScheme.CHANNELS), palette_visible=self._palette_visible,
        )
        try:
            save_settings(self.settings)
        except OSError as exc:
            # An exception that reaches the Qt event loop aborts the process, and
            # this runs from seven different slots, so it must not escape here.
            log.error("Could not save settings to %s: %s", SETTINGS_PATH, exc)
            self.status_label.setText(f"Settings not saved: {exc}")

    def closeEvent(self, event):
        # Same rule as the disconnect path: never close the port under a reader
        # that is still running, it wedges the USB-serial driver.
        stopped = self.stop_acquisition()
        if self.device:
            if stopped:
                self.device.close()
            else:
                log.error("Not closing %s: the acquisition thread is still running", self.device.port)
        if self._log_handler is not None:
            logging.getLogger().removeHandler(self._log_handler)
            self._log_handler = None
        self._save_settings()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F10:
            self.showFullScreen()
        elif event.key() == Qt.Key_Escape:
            self.showNormal()
        else:
            super().keyPressEvent(event)
