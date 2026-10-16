"""Resistance unit helpers shared by both UIs (and covered by tests)."""
from __future__ import annotations

import re
from typing import Optional

# Written as an escape on purpose: U+2126 and U+03A9 look identical in an editor,
# so a literal here silently folds the two and the fold below becomes a no-op
# (a "kΩ" reading would then be off by 1000x, and `R` ranges would be dropped).
OHM_SIGN = "\u2126"      # OHM SIGN, as sent by some firmware
GREEK_OMEGA = "\u03a9"   # GREEK CAPITAL OMEGA, as typed on a keyboard
NAN_TEXT = f"— {GREEK_OMEGA}"
# Multimeter convention for "above full scale": an open input saturates the
# range, so the reading is not a resistance at all.
OVERLOAD_TEXT = "OL"

KILO_OHM = f"k{GREEK_OMEGA}"
MEGA_OHM = f"M{GREEK_OMEGA}"
OHM_UNITS = (GREEK_OMEGA, KILO_OHM, f"K{GREEK_OMEGA}", MEGA_OHM, f"m{GREEK_OMEGA}")

# The `R` answer looks like "CH0 -> Range: 0MΩ - 2MΩ". The supply pseudo channel
# answers in volts ("CH8 -> Range: 0V - 5V") and is not a resistance range.
RANGE_RE = re.compile(
    r"CH(\d+)\s*->\s*Range:\s*([\d.]+)\s*([^\d\s-]*)\s*-\s*([\d.]+)\s*([^\d\s-]*)"
)


def normalize_ohm_unit(unit: str) -> str:
    """Fold OHM SIGN (U+2126) onto GREEK CAPITAL OMEGA (U+03A9)."""
    return unit.strip().replace(OHM_SIGN, GREEK_OMEGA)


def to_ohms(value: float, unit: str) -> float:
    """Convert a device value with its unit prefix (MΩ, kΩ, mΩ, Ω) to ohms."""
    normalized = normalize_ohm_unit(unit)
    if normalized.startswith(MEGA_OHM):
        return value * 1_000_000
    if normalized.startswith((KILO_OHM, f"K{GREEK_OMEGA}")):
        return value * 1_000
    if normalized.startswith(f"m{GREEK_OMEGA}"):
        return value / 1_000
    return value


def parse_channel_ranges(text: str) -> dict[int, float]:
    """Upper limit in ohms per channel, parsed from the device's `R` answer.

    Channels whose range is not expressed in ohms are skipped, so the voltage
    range of the supply pseudo channel never becomes a resistance limit.
    """
    ranges: dict[int, float] = {}
    for match in RANGE_RE.finditer(text or ""):
        channel, low, low_unit, high, high_unit = match.groups()
        low_unit = normalize_ohm_unit(low_unit)
        high_unit = normalize_ohm_unit(high_unit)
        if low_unit not in OHM_UNITS or high_unit not in OHM_UNITS:
            continue
        ranges[int(channel)] = to_ohms(float(high), high_unit)
    return ranges


def format_resistance(value: float, full_scale: Optional[float] = None) -> str:
    """Human readable resistance with an SI prefix.

    NaN renders as a dash. When the channel's full-scale resistance is known
    and the reading reaches it, the value is reported as ``OL`` instead of a
    number: at full scale the input is open or out of range.
    """
    if value != value:
        return NAN_TEXT
    if full_scale is not None and full_scale > 0 and abs(value) >= full_scale:
        return OVERLOAD_TEXT
    magnitude = abs(value)
    if magnitude >= 1_000_000:
        return f"{value / 1_000_000:,.5g} {MEGA_OHM}"
    if magnitude >= 1_000:
        return f"{value / 1_000:,.5g} {KILO_OHM}"
    return f"{value:,.5g} {GREEK_OMEGA}"
