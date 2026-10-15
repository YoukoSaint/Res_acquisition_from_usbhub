"""Resistance unit helpers shared by the Qt UI (and covered by tests)."""
from __future__ import annotations

OHM_SIGN = "Ω"      # Ω as sent by some firmware (OHM SIGN)
GREEK_OMEGA = "Ω"   # Ω as typed on a keyboard (GREEK CAPITAL OMEGA)
NAN_TEXT = f"— {GREEK_OMEGA}"


def to_ohms(value: float, unit: str) -> float:
    """Convert a device value with its unit prefix (MΩ, kΩ, mΩ, Ω) to ohms."""
    normalized = unit.strip().replace(OHM_SIGN, GREEK_OMEGA)
    if normalized.startswith(f"M{GREEK_OMEGA}"):
        return value * 1_000_000
    if normalized.startswith((f"k{GREEK_OMEGA}", f"K{GREEK_OMEGA}")):
        return value * 1_000
    if normalized.startswith(f"m{GREEK_OMEGA}"):
        return value / 1_000
    return value


def format_resistance(value: float) -> str:
    """Human readable resistance with an SI prefix; NaN renders as a dash."""
    if value != value:
        return NAN_TEXT
    magnitude = abs(value)
    if magnitude >= 1_000_000:
        return f"{value / 1_000_000:,.5g} M{GREEK_OMEGA}"
    if magnitude >= 1_000:
        return f"{value / 1_000:,.5g} k{GREEK_OMEGA}"
    return f"{value:,.5g} {GREEK_OMEGA}"
