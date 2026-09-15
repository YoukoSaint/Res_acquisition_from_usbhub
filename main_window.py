from __future__ import annotations

import logging
import random
import time

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QStatusBar, QVBoxLayout, QWidget,
)

from color_scheme import ColorScheme, get_stylesheet
from color_panel import ColorPanel
from plot_widgets import ResistancePlot
from protocol_Reshub import AcquisitionLoop, DEVICE_PROFILES, Sample, SerialResHub
from settings_manager import load_settings, save_settings


log = logging.getLogger(__name__)
audit_log = logging.getLogger("audit.user")


class Bridge(QObject):
    sample = pyqtSignal(object)
    error = pyqtSignal(object)


class QtLogHandler(logging.Handler):
    def __init__(self, sink):
        super().__init__(logging.INFO)
        self.sink = sink

    def emit(self, record):
        self.sink(self.format(record))


class MainWindow(QMainWindow):
    def __init__(self, demo: bool = False):
        super().__init__()
        self.demo = demo
        self.settings = load_settings()
        self.device = None
        self.worker = None
        self.bridge = Bridge()
        self.bridge.sample.connect(self._on_sample)
        self.bridge.error.connect(self._on_error)
        self._latest = [float("nan")] * 4
        self._palette_visible = True
        self._demo_counter = 0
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
        controls = QWidget()
        controls.setFixedWidth(310)
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(0, 0, 0, 0)
        device_box = QGroupBox("Device")
        df = QFormLayout(device_box)
        self.port = QComboBox()
        self.refresh_btn = QPushButton("Refresh")
        port_row = QHBoxLayout(); port_row.addWidget(self.port, 1); port_row.addWidget(self.refresh_btn)
        self.model = QComboBox(); self.model.addItems(DEVICE_PROFILES)
        self.baud = QComboBox(); self.baud.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.connect_btn = QPushButton("Connect"); self.connect_btn.setObjectName("primary")
        df.addRow("USB port", port_row); df.addRow("Model", self.model); df.addRow("Baud", self.baud); df.addRow(self.connect_btn)
        cl.addWidget(device_box)

        acq_box = QGroupBox("Acquisition")
        af = QFormLayout(acq_box)
        self.rate = QDoubleSpinBox(); self.rate.setRange(0.1, 2000); self.rate.setDecimals(1); self.rate.setSuffix(" Hz")
        self.window = QDoubleSpinBox(); self.window.setRange(1, 3600); self.window.setSuffix(" s")
        self.channel_checks = [QCheckBox(f"CH{i}") for i in range(4)]
        channel_row = QGridLayout()
        for i, checkbox in enumerate(self.channel_checks): channel_row.addWidget(checkbox, i // 2, i % 2)
        self.apply_btn = QPushButton("Apply to device")
        self.start_btn = QPushButton("Start"); self.start_btn.setObjectName("primary")
        self.stop_btn = QPushButton("Stop"); self.stop_btn.setObjectName("danger"); self.stop_btn.setEnabled(False)
        actions = QHBoxLayout(); actions.addWidget(self.start_btn); actions.addWidget(self.stop_btn)
        af.addRow("Sample rate", self.rate); af.addRow("Time window", self.window); af.addRow("Channels", channel_row); af.addRow(self.apply_btn); af.addRow(actions)
        cl.addWidget(acq_box)
        note = QLabel("Device ceiling: 2 kHz\nUSB achieved rate is measured live.")
        note.setObjectName("muted"); note.setWordWrap(True)
        cl.addWidget(note); cl.addStretch()
        content.addWidget(controls)

        center = QVBoxLayout()
        metrics = QHBoxLayout()
        self.metric_labels = []
        for i in range(4):
            card = QFrame(objectName="metricCard"); card_layout = QVBoxLayout(card)
            label = QLabel(f"CH{i}  RESISTANCE"); label.setObjectName("muted")
            value = QLabel("— Ω"); value.setObjectName("metric")
            card_layout.addWidget(label); card_layout.addWidget(value)
            metrics.addWidget(card); self.metric_labels.append(value)
        center.addLayout(metrics)
        self.plot = ResistancePlot(4)
        center.addWidget(self.plot, 1)
        self.log_view = QPlainTextEdit(); self.log_view.setReadOnly(True); self.log_view.setMaximumBlockCount(500); self.log_view.setFixedHeight(125)
        center.addWidget(self.log_view)
        content.addLayout(center, 1)
        self.palette_toggle = QPushButton("▶")
        self.palette_toggle.setFixedWidth(18)
        self.palette_toggle.setToolTip("Hide color palette")
        content.addWidget(self.palette_toggle)
        self.color_panel = ColorPanel()
        content.addWidget(self.color_panel)
        status = QStatusBar(); self.setStatusBar(status)
        self.status_label = QLabel("Ready")
        self.rate_label = QLabel("Target 0.0 Hz   /   Actual 0.0 Hz")
        status.addWidget(self.status_label, 1); status.addPermanentWidget(self.rate_label)

    def _connect_signals(self):
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.connect_btn.clicked.connect(self.toggle_connection)
        self.model.currentTextChanged.connect(self._model_changed)
        self.apply_btn.clicked.connect(self.apply_device_settings)
        self.start_btn.clicked.connect(self.start_acquisition)
        self.stop_btn.clicked.connect(self.stop_acquisition)
        self.palette_toggle.clicked.connect(self._toggle_palette)
        self.color_panel.color_changed.connect(self._color_changed)
        self.color_panel.channel_changed.connect(self._channel_color_changed)
        self.color_panel.reset_requested.connect(self.color_panel.reset)

    def _apply_settings(self):
        self.model.setCurrentText(self.settings["model"])
        self.baud.setCurrentText(str(self.settings["baudrate"]))
        self.rate.setValue(self.settings["sample_rate_hz"])
        self.window.setValue(self.settings["window_seconds"])
        colors = self.settings.get("colors", {})
        for role, value in colors.items(): ColorScheme.set_color(role, value)
        channels = self.settings.get("channel_colors", [])
        for index, value in enumerate(channels[:4]):
            if ColorScheme._pattern.fullmatch(value): ColorScheme.CHANNELS[index] = value.upper()
        self.color_panel.sync()
        self._palette_visible = self.settings.get("palette_visible", True)
        self.color_panel.setVisible(self._palette_visible)
        self.palette_toggle.setText("▶" if self._palette_visible else "◀")
        QApplication.instance().setStyleSheet(get_stylesheet())
        self.plot.refresh_colors()
        self._model_changed(self.model.currentText())

    def _install_ui_logging(self):
        handler = QtLogHandler(self.log_view.appendPlainText)
        handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(handler)

    def refresh_ports(self):
        current = self.port.currentData()
        self.port.clear()
        for device, description in SerialResHub.available_ports():
            self.port.addItem(f"{device} — {description}", device)
        if self.demo and self.port.count() == 0: self.port.addItem("DEMO — simulated device", "DEMO")
        index = self.port.findData(current)
        if index >= 0: self.port.setCurrentIndex(index)
        log.info("[transport=serial][addr=scan] Discovery completed: ports=%d", self.port.count())

    def _profile(self): return DEVICE_PROFILES[self.model.currentText()]

    def _model_changed(self, model):
        profile = DEVICE_PROFILES[model]
        self.rate.setMaximum(profile.max_sample_rate_hz)
        self.plot.set_channels(profile.channels)
        for index, checkbox in enumerate(self.channel_checks):
            checkbox.setVisible(index < profile.channels); checkbox.setChecked(index < profile.channels)

    def _toggle_palette(self):
        self._palette_visible = not self._palette_visible
        self.color_panel.setVisible(self._palette_visible)
        self.palette_toggle.setText("▶" if self._palette_visible else "◀")
        self.palette_toggle.setToolTip("Hide color palette" if self._palette_visible else "Show color palette")
        self._save_settings()

    def _color_changed(self, role, value):
        if ColorScheme.set_color(role, value):
            QApplication.instance().setStyleSheet(get_stylesheet())
            self.plot.refresh_colors()
            audit_log.info("USER_ACTION | user=local-ui | action=palette_change | resource=%s | new=%s | result=SUCCESS", role, value)
            self._save_settings()

    def _channel_color_changed(self, index, value):
        if ColorScheme._pattern.fullmatch(value):
            ColorScheme.CHANNELS[index] = value.upper()
            self.plot.refresh_colors(); self._save_settings()

    def toggle_connection(self):
        if self.demo: return
        if self.device and self.device.is_open:
            self.stop_acquisition(); self.device.close(); self.device = None
            self.connect_btn.setText("Connect"); self.connection_badge.setText("●  DISCONNECTED")
            return
        port = self.port.currentData()
        if not port: QMessageBox.warning(self, "No device", "No USB serial port was found."); return
        try:
            self.device = SerialResHub(port, int(self.baud.currentText())); self.device.open()
            self.connect_btn.setText("Disconnect"); self.connection_badge.setText("●  CONNECTED")
            audit_log.info("USER_ACTION | user=local-ui | action=connect | resource=%s | result=SUCCESS", port)
        except Exception as exc: self._on_error(exc)

    def apply_device_settings(self):
        self._save_settings()
        if self.demo: log.info("Demo settings applied (target=%.1f Hz)", self.rate.value()); return
        if not self.device or not self.device.is_open: QMessageBox.information(self, "Not connected", "Connect a device first."); return
        try:
            old = self.settings.get("sample_rate_hz")
            self.device.configure(self._profile(), self.rate.value())
            audit_log.info("USER_ACTION | user=local-ui | action=config_change | resource=sample_rate | old=%.1fHz new=%.1fHz | result=SUCCESS", old, self.rate.value())
        except Exception as exc: self._on_error(exc)

    def start_acquisition(self):
        if self.worker and self.worker.is_alive(): return
        if self.demo: self._start_demo(); return
        if not self.device or not self.device.is_open: QMessageBox.information(self, "Not connected", "Connect a device first."); return
        active = tuple(index for index, c in enumerate(self.channel_checks) if c.isVisible() and c.isChecked())
        if not active: QMessageBox.warning(self, "No channels", "Enable at least one channel."); return
        try:
            for index, checkbox in enumerate(self.channel_checks[:self._profile().channels]):
                self.device.exchange(f"S{index}={int(checkbox.isChecked())}")
            self.device.configure(self._profile(), self.rate.value())
        except Exception as exc: self._on_error(exc); return
        self.plot.clear(); self.worker = AcquisitionLoop(self.device, self.rate.value(), active, self.bridge.sample.emit, self.bridge.error.emit); self.worker.start()
        self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True); self.status_label.setText("Acquiring")

    def stop_acquisition(self):
        if self.demo: self._demo_timer.stop()
        if self.worker: self.worker.stop(); self.worker.join(timeout=1.0); self.worker = None
        self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False); self.status_label.setText("Stopped")

    def _on_sample(self, sample: Sample):
        self.plot.append(sample.monotonic_s, sample.values, self.window.value())
        for index, value in enumerate(sample.values):
            self.metric_labels[index].setText(f"{value:,.4g} {sample.units[index] or 'Ω'}")
        actual = self.worker.actual_hz if self.worker else self.rate.value()
        self.rate_label.setText(f"Target {self.rate.value():.1f} Hz   /   Actual {actual:.1f} Hz")

    def _on_error(self, exc):
        log.error("Acquisition operation failed: %s", exc)
        self.status_label.setText(f"Error: {exc}"); self.stop_acquisition()

    def _start_demo(self):
        self.connection_badge.setText("●  DEMO STREAM")
        self.status_label.setText("Acquiring simulated resistance")
        self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True)
        self.plot.clear(); self._demo_timer.start(max(16, round(1000 / min(self.rate.value(), 60))))
        log.info("Acquisition started (mode=demo, target=%.1f Hz, channels=%d)", self.rate.value(), self._profile().channels)

    def _demo_tick(self):
        self._demo_counter += 1
        values = tuple(1000 * (i + 1) + 80 * __import__('math').sin(self._demo_counter / (9 + i * 3)) + random.gauss(0, 4) for i in range(self._profile().channels))
        self._on_sample(Sample(time.monotonic(), values, tuple("Ω" for _ in values)))

    def _save_settings(self):
        self.settings.update(
            model=self.model.currentText(), baudrate=int(self.baud.currentText()),
            sample_rate_hz=self.rate.value(), window_seconds=self.window.value(),
            colors={role: getattr(ColorScheme, role) for role in ("TEXT", "LIGHT", "DARK", "LINE", "ACCENT", "GRID")},
            channel_colors=list(ColorScheme.CHANNELS), palette_visible=self._palette_visible,
        )
        save_settings(self.settings)

    def closeEvent(self, event):
        self.stop_acquisition()
        if self.device: self.device.close()
        self._save_settings(); event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F10: self.showFullScreen()
        elif event.key() == Qt.Key_Escape: self.showNormal()
        else: super().keyPressEvent(event)
