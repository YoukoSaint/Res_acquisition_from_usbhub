"""Simulated resistance values for ``--demo`` (shared by the Qt and web UIs)."""
from __future__ import annotations

import math
import random


def demo_values(counter: int, channels: int) -> tuple[float, ...]:
    """One simulated sample: a slow sine per channel around 1 kΩ * (channel + 1)."""
    return tuple(
        1000 * (index + 1)
        + 80 * math.sin(counter / (9 + index * 3))
        + random.gauss(0, 4)
        for index in range(channels)
    )
