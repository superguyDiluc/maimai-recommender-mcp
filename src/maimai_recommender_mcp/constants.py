"""Single-source-of-truth maimai DX game constants shared across schema, store, and engines.

This module intentionally has zero internal imports to avoid circular dependencies
between `schema.py` and `data/rating.py` (which re-exports all symbols here).
"""

from __future__ import annotations

from decimal import Decimal

# Best 50 pool capacities.
B35_SIZE = 35
B15_SIZE = 15
B50_SIZE = B35_SIZE + B15_SIZE

# Headroom limits for future version updates.
MAX_DS = 16.0
MAX_TARGET_RATING = 20000

# Official maimai DX multipliers derived from exact Decimal constants.
SSS_MULTIPLIER: float = float(Decimal("21.6"))
SSSP_MULTIPLIER: float = float(Decimal("100.5") * Decimal("22.4") / Decimal("100"))

# Default and extended achievement target lines for official `ds` gain projections.
DEFAULT_RATING_TARGETS: tuple[tuple[str, float], ...] = (
    ("SS+", 99.5),
    ("SSS", 100.0),
    ("SSS+", 100.5),
)

EXTENDED_RATING_TARGETS: tuple[tuple[str, float], ...] = (
    ("S+", 98.0),
    ("SS", 99.0),
    ("SS+", 99.5),
    ("SSS", 100.0),
    ("SSS+", 100.5),
)

__all__ = [
    "B15_SIZE",
    "B35_SIZE",
    "B50_SIZE",
    "DEFAULT_RATING_TARGETS",
    "EXTENDED_RATING_TARGETS",
    "MAX_DS",
    "MAX_TARGET_RATING",
    "SSSP_MULTIPLIER",
    "SSS_MULTIPLIER",
]
