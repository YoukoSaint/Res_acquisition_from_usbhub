"""Render deterministic UI screenshots for release documentation."""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

import app_paths
import settings_manager
from logging_config import setup_logging
from main_window import MainWindow


def main() -> int:
    output = app_paths.SCREENSHOT_DIR
    output.mkdir(exist_ok=True)
    # Switching the board below runs the same save path as a click in the UI, so
    # point the settings file at a scratch copy first: otherwise capturing the
    # screenshots silently overwrites the operator's settings.json. It also makes
    # the grabs deterministic, since they then start from the defaults.
    scratch = tempfile.mkdtemp(prefix="reshub-screenshots-")
    settings_manager.SETTINGS_PATH = Path(scratch) / "settings.json"
    setup_logging()
    app = QApplication(sys.argv)
    window = MainWindow(demo=True)
    window.resize(1440, 900)
    window.show()

    def select_four_channel_board():
        # The window starts on whatever board settings.json remembers, so pin it
        # before the first grab: otherwise the "4ch" screenshot is nondeterministic.
        window.model.setCurrentText("ER41T")
        window.rate.setValue(250.0)

    def capture_four_channel():
        window.grab().save(str(output / "reshub-main-4ch.png"), "PNG")
        window.model.setCurrentText("ER21T")
        window.rate.setValue(250.0)
        window.window_spin.setValue(15.0)
        QTimer.singleShot(500, capture_two_channel)

    def capture_two_channel():
        window.grab().save(str(output / "reshub-main-2ch.png"), "PNG")
        window.model.setCurrentText("ER41T")
        window.rate.setValue(2000.0)
        window.status_label.setText("Configured: P=500 µs / device ceiling")
        QTimer.singleShot(300, capture_rate_panel)

    def capture_rate_panel():
        window.grab().save(str(output / "reshub-sampling-rate.png"), "PNG")
        window.close()
        app.quit()

    QTimer.singleShot(200, select_four_channel_board)
    QTimer.singleShot(1400, capture_four_channel)
    try:
        return app.exec_()
    finally:
        # After the event loop: closing the window saves the settings once more.
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
