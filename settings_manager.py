from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile


log = logging.getLogger(__name__)
DEFAULTS = {"model": "ER21C", "baudrate": 115200, "sample_rate_hz": 10.0, "window_seconds": 30.0}


def load_settings(path: str | Path = "settings.json") -> dict:
    target = Path(path)
    if not target.exists():
        return dict(DEFAULTS)
    try:
        return {**DEFAULTS, **json.loads(target.read_text(encoding="utf-8"))}
    except Exception:
        log.exception("Configuration load failed: path=%s. Defaults will be used.", target)
        return dict(DEFAULTS)


def save_settings(data: dict, path: str | Path = "settings.json") -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name, suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        log.debug("FILE_IO | op=replace kind=config path=%s bytes=%d", target, target.stat().st_size)
    except Exception:
        log.exception("FILE_IO | op=write kind=config path=%s result=failed", target)
        raise
