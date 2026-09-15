from __future__ import annotations

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QColorDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from color_scheme import ColorScheme


EDITABLE_ROLES = (
    ("TEXT", "Text"), ("LIGHT", "Surface"), ("DARK", "Background"),
    ("LINE", "Borders"), ("ACCENT", "Accent"), ("GRID", "Chart grid"),
)
DEFAULT_COLORS = {role: getattr(ColorScheme, role) for role, _ in EDITABLE_ROLES}
DEFAULT_CHANNELS = tuple(ColorScheme.CHANNELS)


class ColorRow(QWidget):
    changed = pyqtSignal(str)

    def __init__(self, label: str, value: str):
        super().__init__()
        layout = QHBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(5)
        self.swatch = QFrame(); self.swatch.setFixedSize(16, 16)
        self.label = QLabel(label); self.label.setMinimumWidth(62)
        self.input = QLineEdit(value); self.input.setMaxLength(7); self.input.setFixedWidth(78)
        self.pick = QPushButton("…"); self.pick.setFixedWidth(28); self.pick.setToolTip("Open system color picker")
        layout.addWidget(self.swatch); layout.addWidget(self.label); layout.addWidget(self.input); layout.addWidget(self.pick)
        self.input.editingFinished.connect(self._from_hex)
        self.pick.clicked.connect(self._from_picker)
        self.set_color(value, emit=False)

    def _from_hex(self):
        color = QColor(self.input.text())
        if color.isValid(): self.set_color(color.name().upper())
        else: self.input.setText(self._value)

    def _from_picker(self):
        color = QColorDialog.getColor(QColor(self._value), self, f"Choose {self.label.text()} color")
        if color.isValid(): self.set_color(color.name().upper())

    def set_color(self, value: str, emit: bool = True):
        self._value = value.upper(); self.input.setText(self._value)
        self.swatch.setStyleSheet(f"background:{self._value}; border:1px solid #80958E; border-radius:3px;")
        if emit: self.changed.emit(self._value)


class ColorPanel(QWidget):
    color_changed = pyqtSignal(str, str)
    channel_changed = pyqtSignal(int, str)
    reset_requested = pyqtSignal()

    def __init__(self):
        super().__init__(); self.setFixedWidth(205)
        layout = QVBoxLayout(self); layout.setContentsMargins(6, 0, 0, 0)
        base = QGroupBox("Interface palette"); base_layout = QVBoxLayout(base)
        self.rows = {}
        for role, label in EDITABLE_ROLES:
            row = ColorRow(label, getattr(ColorScheme, role))
            row.changed.connect(lambda value, r=role: self.color_changed.emit(r, value))
            base_layout.addWidget(row); self.rows[role] = row
        layout.addWidget(base)
        curves = QGroupBox("Channel curves"); curves_layout = QVBoxLayout(curves)
        self.channel_rows = []
        for index, value in enumerate(ColorScheme.CHANNELS):
            row = ColorRow(f"CH{index}", value)
            row.changed.connect(lambda color, i=index: self.channel_changed.emit(i, color))
            curves_layout.addWidget(row); self.channel_rows.append(row)
        layout.addWidget(curves)
        reset = QPushButton("Reset palette"); reset.clicked.connect(self.reset_requested)
        layout.addWidget(reset); layout.addStretch()

    def sync(self):
        for role, row in self.rows.items(): row.set_color(getattr(ColorScheme, role), emit=False)
        for index, row in enumerate(self.channel_rows): row.set_color(ColorScheme.CHANNELS[index], emit=False)

    def reset(self):
        for role, value in DEFAULT_COLORS.items(): self.rows[role].set_color(value)
        for index, value in enumerate(DEFAULT_CHANNELS): self.channel_rows[index].set_color(value)
