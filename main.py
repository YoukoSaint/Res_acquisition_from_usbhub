from __future__ import annotations

import argparse
import logging
import sys

from PyQt5.QtWidgets import QApplication

from logging_config import setup_logging
from main_window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser(description="ResHub resistance acquisition UI")
    parser.add_argument("--demo", action="store_true", help="run with simulated resistance data")
    args = parser.parse_args()
    setup_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("ResHub")
    window = MainWindow(demo=args.demo)
    window.show()
    logging.getLogger(__name__).info("Application started (demo=%s)", args.demo)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
