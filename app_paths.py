"""Filesystem locations shared by both UIs.

Anchored to the application directory instead of the current working
directory, so ``python /path/to/main.py`` from anywhere reads and writes the
same ``settings.json`` and ``logs/``.
"""
from __future__ import annotations

import sys
from pathlib import Path


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        # PyInstaller: __file__ lives in a temporary extraction directory.
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = _app_dir()
SETTINGS_PATH = APP_DIR / "settings.json"
LOG_DIR = APP_DIR / "logs"
SCREENSHOT_DIR = APP_DIR / "screenshots"
