"""Render deterministic UI screenshots for release documentation."""
from __future__ import annotations

from pathlib import Path
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from logging_config import setup_logging
from main_window import MainWindow


def main() -> int:
    output = Path("screenshots")
    output.mkdir(exist_ok=True)
    setup_logging()
    app = QApplication(sys.argv)
    window = MainWindow(demo=True)
    window.resize(1440, 900)
    window.show()

    def capture_four_channel():
        window.grab().save(str(output / "reshub-main-4ch.png"), "PNG")
        window.model.setCurrentText("ER21T")
        window.rate.setValue(250.0)
        window.window.setValue(15.0)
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

    QTimer.singleShot(1200, capture_four_channel)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
