from __future__ import annotations

import re


class ColorScheme:
    TEXT = "#D8E6E1"
    LIGHT = "#162621"
    DARK = "#0B1412"
    LINE = "#315248"
    ACCENT = "#64F3BD"
    WARNING = "#FFB86B"
    GRID = "#29463E"
    CHANNELS = ["#64F3BD", "#62B6FF", "#FFB86B", "#FF7C99"]
    _pattern = re.compile(r"^#[0-9A-Fa-f]{6}$")

    @classmethod
    def set_color(cls, role: str, value: str) -> bool:
        role = role.upper()
        if not cls._pattern.fullmatch(value) or not hasattr(cls, role):
            return False
        setattr(cls, role, value.upper())
        return True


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
    QGroupBox {{ background:{c.LIGHT}; border:1px solid {c.LINE}; border-radius:8px; margin-top:14px; padding:12px 8px 8px; font-weight:650; }}
    QGroupBox::title {{ subcontrol-origin:margin; left:12px; padding:0 5px; color:{c.ACCENT}; }}
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background:#101D19; border:1px solid {c.LINE}; border-radius:5px; padding:6px; min-height:20px; }}
    QPushButton {{ background:#1A3029; border:1px solid {c.LINE}; border-radius:6px; padding:7px 12px; font-weight:600; }}
    QPushButton:hover {{ border-color:{c.ACCENT}; color:{c.ACCENT}; }}
    QPushButton#primary {{ background:{c.ACCENT}; color:#07110E; border-color:{c.ACCENT}; }}
    QPushButton#danger {{ color:{c.WARNING}; }}
    QPlainTextEdit {{ background:#08100E; border:1px solid {c.LINE}; font-family:'Consolas'; font-size:11px; }}
    QCheckBox {{ spacing:7px; }}
    """
