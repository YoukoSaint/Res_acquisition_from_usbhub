from __future__ import annotations

import copy
import json
import logging
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import app_paths
from color_scheme import COLOR_ROLES, EDITABLE_CHANNELS, HEX_PATTERN
from protocol_Reshub import DEVICE_PROFILES


log = logging.getLogger(__name__)

# Looked up at call time so tests (and embedders) can redirect it.
SETTINGS_PATH = app_paths.SETTINGS_PATH

BAUD_RATES = (9600, 19200, 38400, 57600, 115200)
RATE_RANGE = (0.1, 2000.0)
WINDOW_RANGE = (1.0, 3600.0)

DEFAULTS: dict[str, Any] = {
    "model": "ER21C",
    "baudrate": 115200,
    "sample_rate_hz": 10.0,
    "window_seconds": 30.0,
    "colors": {},            # role -> "#RRGGBB" overrides of color_scheme.DEFAULT_COLORS
    "channel_colors": [],    # overrides of the first four channel colours
    "palette_visible": True,
    # Per-board memory: {"ER41T": {"sample_rate_hz": 250.0, "channels": [0, 2]}}
    "board_prefs": {},
}


def _number(value: Any, low: float, high: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not low <= value <= high:
        return None
    return float(value)


def _is_hex(value: Any) -> bool:
    return isinstance(value, str) and bool(HEX_PATTERN.fullmatch(value))


def _board_prefs(raw: Any) -> dict[str, dict[str, Any]]:
    prefs: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return prefs
    for model, entry in raw.items():
        profile = DEVICE_PROFILES.get(model)
        if profile is None or not isinstance(entry, dict):
            continue
        clean: dict[str, Any] = {}
        rate = _number(entry.get("sample_rate_hz"), *RATE_RANGE)
        if rate is not None:
            clean["sample_rate_hz"] = rate
        channels = entry.get("channels")
        if isinstance(channels, list):
            clean["channels"] = sorted({
                c for c in channels
                if isinstance(c, int) and not isinstance(c, bool) and 0 <= c < profile.channels
            })
        if clean:
            prefs[model] = clean
    return prefs


def sanitize_settings(raw: Any) -> dict[str, Any]:
    """Return a complete, valid settings dict built from untrusted ``raw``.

    Invalid or missing entries fall back to ``DEFAULTS`` one key at a time, so
    a single bad value never discards the rest of the user's configuration.
    """
    result = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():          # keep keys written by newer versions
        if key not in DEFAULTS:
            result[key] = value

    model = raw.get("model")
    if isinstance(model, str) and model in DEVICE_PROFILES:
        result["model"] = model
    baudrate = raw.get("baudrate")
    if isinstance(baudrate, int) and not isinstance(baudrate, bool) and baudrate in BAUD_RATES:
        result["baudrate"] = baudrate
    rate = _number(raw.get("sample_rate_hz"), *RATE_RANGE)
    if rate is not None:
        result["sample_rate_hz"] = rate
    window = _number(raw.get("window_seconds"), *WINDOW_RANGE)
    if window is not None:
        result["window_seconds"] = window

    colors = raw.get("colors")
    if isinstance(colors, dict):
        result["colors"] = {
            role.upper(): value.upper() for role, value in colors.items()
            if isinstance(role, str) and role.upper() in COLOR_ROLES and _is_hex(value)
        }
    channel_colors = raw.get("channel_colors")
    if isinstance(channel_colors, list):
        result["channel_colors"] = [
            value.upper() if _is_hex(value) else None
            for value in channel_colors[:EDITABLE_CHANNELS]
        ]
    if isinstance(raw.get("palette_visible"), bool):
        result["palette_visible"] = raw["palette_visible"]
    result["board_prefs"] = _board_prefs(raw.get("board_prefs"))
    return result


def _quarantine(target: Path) -> None:
    """Move an unreadable settings file aside so the next autosave cannot destroy it."""
    backup = target.with_name(f"{target.name}.corrupt-{time.strftime('%Y%m%d_%H%M%S')}")
    try:
        os.replace(target, backup)
        log.error("FILE_IO | op=rename kind=config path=%s -> %s reason=unreadable", target, backup)
    except OSError:
        log.exception("FILE_IO | op=rename kind=config path=%s result=failed", target)


def load_settings(path: Optional[str | Path] = None) -> dict[str, Any]:
    target = Path(path) if path is not None else Path(SETTINGS_PATH)
    if not target.exists():
        return sanitize_settings({})
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("top-level JSON value is not an object")
    except (OSError, ValueError):
        log.critical(
            "FILE_IO | op=read kind=config path=%s result=failed; defaults will be used",
            target, exc_info=True,
        )
        _quarantine(target)
        return sanitize_settings({})
    return sanitize_settings(raw)


def save_settings(data: dict, path: Optional[str | Path] = None) -> None:
    """Atomically write sanitized settings (temp file + ``os.replace``)."""
    target = Path(path) if path is not None else Path(SETTINGS_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = sanitize_settings(data)
    fd, temporary = tempfile.mkstemp(prefix=target.name, suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(clean, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        log.debug("FILE_IO | op=replace kind=config path=%s bytes=%d", target, target.stat().st_size)
    except Exception:
        log.exception("FILE_IO | op=write kind=config path=%s result=failed", target)
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
