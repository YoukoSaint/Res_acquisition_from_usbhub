from __future__ import annotations

from collections import deque
import time

import pyqtgraph as pg
from PyQt5.QtWidgets import QWidget, QVBoxLayout

from color_scheme import ColorScheme, channel_color
from protocol_Reshub import MAX_CHANNELS


class ResistancePlot(QWidget):
    # Keeps the default 30-second window complete at 500 Hz with ample margin.
    MAX_POINTS = 30_000

    def __init__(self, channels: int = 4):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plot = pg.PlotWidget()
        self.plot.setLabel("left", "Resistance", units="Ω")
        self.plot.setLabel("bottom", "Elapsed", units="s")
        self.plot.showGrid(x=True, y=True, alpha=0.22)
        self.plot.addLegend(offset=(12, 12))
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setClipToView(True)
        layout.addWidget(self.plot)
        self._times = deque(maxlen=self.MAX_POINTS)
        self._values = [deque(maxlen=self.MAX_POINTS) for _ in range(MAX_CHANNELS)]
        self._curves = [self.plot.plot(name=f"CH{i}") for i in range(MAX_CHANNELS)]
        self._visible_channels = channels
        self._active = frozenset(range(channels))
        self._origin = time.monotonic()
        self.refresh_colors()
        self.set_channels(channels)

    def set_channels(self, count: int, active=None) -> None:
        """Show curves for the first ``count`` channels, limited to ``active`` if given."""
        self._visible_channels = min(count, MAX_CHANNELS)
        self._active = frozenset(range(self._visible_channels) if active is None else active)
        for index, curve in enumerate(self._curves):
            curve.setVisible(index < self._visible_channels and index in self._active)

    def clear(self) -> None:
        self._origin = time.monotonic()
        self._times.clear()
        for values, curve in zip(self._values, self._curves):
            values.clear()
            curve.setData([], [])

    def append(self, monotonic_s: float, values: tuple[float, ...], window_s: float) -> None:
        self.append_batch(((monotonic_s, values),), window_s)

    def append_batch(self, samples, window_s: float) -> None:
        """Append many samples but redraw each curve only once."""
        if not samples:
            return
        for monotonic_s, values in samples:
            elapsed = max(0.0, monotonic_s - self._origin)   # a straggler after clear() would be negative
            self._times.append(elapsed)
            for index in range(MAX_CHANNELS):
                # Pad short rows so every channel deque stays aligned with the time axis.
                self._values[index].append(values[index] if index < len(values) else float("nan"))
        xs = list(self._times)
        for index in range(self._visible_channels):
            if index in self._active:
                self._curves[index].setData(xs, list(self._values[index]))
        if xs:
            self.plot.setXRange(max(0.0, xs[-1] - window_s), max(window_s, xs[-1]), padding=0)

    def refresh_colors(self) -> None:
        self.plot.setBackground(ColorScheme.DARK)
        for index, curve in enumerate(self._curves):
            curve.setPen(pg.mkPen(channel_color(index), width=2.0))
        for axis in ("left", "bottom"):
            self.plot.getAxis(axis).setTextPen(ColorScheme.TEXT)
            self.plot.getAxis(axis).setPen(ColorScheme.LINE)
