from __future__ import annotations

from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(app_name: str = "ResHub", log_dir: str | Path = "logs") -> Path:
    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = directory / f"{app_name}_{stamp}.log"
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()
    file_handler = RotatingFileHandler(path, maxBytes=10 * 1024 * 1024, backupCount=7, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)-7s] %(name)s:%(lineno)d - %(message)s"))
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)-7s] %(message)s"))
    root.addHandler(file_handler)
    root.addHandler(console)
    logging.getLogger(__name__).info("FILE_IO | op=create kind=log path=%s", path)
    return path
