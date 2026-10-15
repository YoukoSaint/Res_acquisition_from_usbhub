"""Check-box list for choosing the acquisition board model.

Exactly one board is active at a time, so the group is exclusive: ticking a
board unticks the previous one and the active box cannot be unticked by
clicking it again. The class mimics the small part of ``QComboBox`` that
``MainWindow`` uses (``currentText`` / ``setCurrentText`` /
``currentTextChanged``) so the rest of the window stays unchanged.
"""
from __future__ import annotations

from typing import Mapping

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QCheckBox, QVBoxLayout, QWidget

from protocol_Reshub import DeviceProfile


class BoardSelector(QWidget):
    currentTextChanged = pyqtSignal(str)

    def __init__(self, profiles: Mapping[str, DeviceProfile]):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._boxes: dict[str, QCheckBox] = {}
        for model, profile in profiles.items():
            text = f"{model}   {profile.channels} ch · {profile.max_sample_rate_hz:g} Hz"
            if profile.experimental:
                text += " · untested"
            box = QCheckBox(text)
            box.setToolTip(profile.note or f"{model}: {profile.channels} channels, up to {profile.max_sample_rate_hz:g} Hz")
            self._group.addButton(box)
            layout.addWidget(box)
            self._boxes[model] = box
        self._current = next(iter(self._boxes))
        self._boxes[self._current].setChecked(True)
        for model, box in self._boxes.items():
            box.toggled.connect(lambda checked, m=model: self._on_toggled(m, checked))

    def _on_toggled(self, model: str, checked: bool) -> None:
        if checked and model != self._current:
            self._current = model
            self.currentTextChanged.emit(model)

    def currentText(self) -> str:
        return self._current

    def setCurrentText(self, model: str) -> None:
        box = self._boxes.get(model)
        if box is not None:
            box.setChecked(True)
