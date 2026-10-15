from __future__ import annotations

import colorsys
import re
from typing import Optional, Sequence


HEX_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")

# Roles that settings.json / the palette may change. Anything else on the
# ColorScheme class (CHANNELS, set_color, ...) must never be overwritten by
# data coming from a file or the network.
COLOR_ROLES = ("TEXT", "LIGHT", "DARK", "LINE", "ACCENT", "WARNING", "GRID")
DEFAULT_COLORS = {
    "TEXT": "#D8E6E1",
    "LIGHT": "#162621",
    "DARK": "#0B1412",
    "LINE": "#315248",
    "ACCENT": "#64F3BD",
    "WARNING": "#FFB86B",
    "GRID": "#29463E",
}
DEFAULT_CHANNEL_COLORS = ("#64F3BD", "#62B6FF", "#FFB86B", "#FF7C99")
EDITABLE_CHANNELS = len(DEFAULT_CHANNEL_COLORS)


class ColorScheme:
    TEXT = DEFAULT_COLORS["TEXT"]
    LIGHT = DEFAULT_COLORS["LIGHT"]
    DARK = DEFAULT_COLORS["DARK"]
    LINE = DEFAULT_COLORS["LINE"]
    ACCENT = DEFAULT_COLORS["ACCENT"]
    WARNING = DEFAULT_COLORS["WARNING"]
    GRID = DEFAULT_COLORS["GRID"]
    CHANNELS = list(DEFAULT_CHANNEL_COLORS)
    _pattern = HEX_PATTERN

    @classmethod
    def set_color(cls, role: str, value: str) -> bool:
        role = role.upper() if isinstance(role, str) else ""
        if role not in COLOR_ROLES:
            return False
        if not isinstance(value, str) or not HEX_PATTERN.fullmatch(value):
            return False
        setattr(cls, role, value.upper())
        return True

    @classmethod
    def set_channel_color(cls, index: int, value: str) -> bool:
        if not isinstance(index, int) or isinstance(index, bool):
            return False
        if not 0 <= index < EDITABLE_CHANNELS:
            return False
        if not isinstance(value, str) or not HEX_PATTERN.fullmatch(value):
            return False
        cls.CHANNELS[index] = value.upper()
        return True


def channel_color(index: int, base: Optional[Sequence[str]] = None) -> str:
    """Colour of channel ``index``.

    The first four channels use the user-editable colours. Boards with more
    channels (ER81C, ERK1C) get deterministic variations of those colours so
    every curve stays distinguishable without needing a picker per channel.
    """
    colors = list(base if base is not None else ColorScheme.CHANNELS)
    if index < len(colors):
        return colors[index]
    source = colors[index % len(colors)]
    red, green, blue = (int(source[pos:pos + 2], 16) / 255 for pos in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    cycle = index // len(colors)
    hue = (hue + 0.07 * cycle) % 1.0
    lightness = min(0.78, max(0.38, lightness + (0.10 if cycle % 2 else -0.08)))
    red, green, blue = colorsys.hls_to_rgb(hue, lightness, saturation)
    return "#{:02X}{:02X}{:02X}".format(round(red * 255), round(green * 255), round(blue * 255))


def resolve_palette(colors=None, channel_overrides=None, channel_count: int = EDITABLE_CHANNELS) -> dict:
    """Effective palette from saved overrides (shared by the Qt and web UIs).

    Invalid or unknown entries are ignored, so untrusted settings can never
    produce an unusable colour.
    """
    roles = dict(DEFAULT_COLORS)
    for role, value in (colors or {}).items():
        if role in COLOR_ROLES and isinstance(value, str) and HEX_PATTERN.fullmatch(value):
            roles[role] = value.upper()
    base = list(DEFAULT_CHANNEL_COLORS)
    for index, value in enumerate(list(channel_overrides or [])[:EDITABLE_CHANNELS]):
        if isinstance(value, str) and HEX_PATTERN.fullmatch(value):
            base[index] = value.upper()
    return {"colors": roles, "channels": [channel_color(i, base) for i in range(channel_count)]}


def get_stylesheet() -> str:
    c = ColorScheme
    return f"""
    QWidget {{ background:{c.DARK}; color:{c.TEXT}; font-family:'Segoe UI'; font-size:12px; }}
    QMainWindow, QStatusBar {{ background:{c.DARK}; }}
    QFrame#header {{ background:{c.LIGHT}; border:1px solid {c.LINE}; border-radius:10px; }}
    QFrame#metricCard {{ background:{c.LIGHT}; border:1px solid {c.LINE}; border-radius:8px; }}
    QLabel#eyebrow {{ color:{c.ACCENT}; font-size:11px; font-weight:700; letter-spacing:2px; }}
    QLabel#title {{ font-size:24px; font-weight:650; }}
    QLabel#metric {{ font-family:'Consolas'; font-size:22px; font-weight:700; }}
    QLabel#muted {{ color:#88A49B; }}
    QLabel#warning {{ color:{c.WARNING}; }}
    QGroupBox {{
        background:{c.LIGHT}; border:1px solid {c.LINE}; border-radius:8px;
        margin-top:14px; padding:12px 8px 8px; font-weight:650;
    }}
    QGroupBox::title {{ subcontrol-origin:margin; left:12px; padding:0 5px; color:{c.ACCENT}; }}
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
        background:#101D19; border:1px solid {c.LINE}; border-radius:5px;
        padding:6px; min-height:20px;
    }}
    QPushButton {{ background:#1A3029; border:1px solid {c.LINE}; border-radius:6px; padding:7px 12px; font-weight:600; }}
    QPushButton:hover {{ border-color:{c.ACCENT}; color:{c.ACCENT}; }}
    QPushButton#primary {{ background:{c.ACCENT}; color:#07110E; border-color:{c.ACCENT}; }}
    QPushButton#danger {{ color:{c.WARNING}; }}
    QPlainTextEdit {{ background:#08100E; border:1px solid {c.LINE}; font-family:'Consolas'; font-size:11px; }}
    QCheckBox {{ spacing:7px; }}
    QCheckBox::indicator {{ width:14px; height:14px; border:1px solid {c.LINE}; border-radius:3px; background:#101D19; }}
    QCheckBox::indicator:checked {{ background:{c.ACCENT}; border-color:{c.ACCENT}; }}
    QCheckBox::indicator:disabled {{ background:{c.LIGHT}; }}
    """
