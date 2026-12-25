"""Official maimai DX single-chart Rating calculation.

STRICTLY uses the official chart constant `ds` and the official piecewise
achievement coefficient table (capped at 100.5000%), floored to an integer
using exact Decimal arithmetic to avoid IEEE-754 flooring bugs.

Never pass `fit_diff` or `personal_diff` to functions in this module.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from maimai_recommender_mcp.constants import (
    B15_SIZE,
    B35_SIZE,
    B50_SIZE,
    DEFAULT_RATING_TARGETS,
    EXTENDED_RATING_TARGETS,
    MAX_DS,
    MAX_TARGET_RATING,
    SSSP_MULTIPLIER,
    SSS_MULTIPLIER,
)
from maimai_recommender_mcp.schema import RatingGainTarget

MAX_EFFECTIVE_ACHIEVEMENT = 100.5
_MAX_ACC_DEC = Decimal("100.5000")
_ONE_HUNDRED = Decimal("100")
_ACC_QUANTUM = Decimal("0.0001")

# Official maimai DX achievement coefficient segments (inclusive lower & upper bounds),
# ordered from lowest achievement to highest.
_COEFF_SEGMENTS_ASC: tuple[tuple[Decimal, Decimal, Decimal], ...] = (
    (Decimal("0.0000"), Decimal("9.9999"), Decimal("0.0")),
    (Decimal("10.0000"), Decimal("19.9999"), Decimal("1.6")),
    (Decimal("20.0000"), Decimal("29.9999"), Decimal("3.2")),
    (Decimal("30.0000"), Decimal("39.9999"), Decimal("4.8")),
    (Decimal("40.0000"), Decimal("49.9999"), Decimal("6.4")),
    (Decimal("50.0000"), Decimal("59.9999"), Decimal("8.0")),
    (Decimal("60.0000"), Decimal("69.9999"), Decimal("9.6")),
    (Decimal("70.0000"), Decimal("74.9999"), Decimal("11.2")),
    (Decimal("75.0000"), Decimal("79.9998"), Decimal("12.0")),
    (Decimal("79.9999"), Decimal("79.9999"), Decimal("12.8")),
    (Decimal("80.0000"), Decimal("89.9999"), Decimal("13.6")),
    (Decimal("90.0000"), Decimal("93.9999"), Decimal("15.2")),
    (Decimal("94.0000"), Decimal("96.9998"), Decimal("16.8")),
    (Decimal("96.9999"), Decimal("96.9999"), Decimal("17.6")),
    (Decimal("97.0000"), Decimal("97.9999"), Decimal("20.0")),
    (Decimal("98.0000"), Decimal("98.9998"), Decimal("20.3")),
    (Decimal("98.9999"), Decimal("98.9999"), Decimal("20.6")),
    (Decimal("99.0000"), Decimal("99.4999"), Decimal("20.8")),
    (Decimal("99.5000"), Decimal("99.9998"), Decimal("21.1")),
    (Decimal("99.9999"), Decimal("99.9999"), Decimal("21.4")),
    (Decimal("100.0000"), Decimal("100.4998"), Decimal("21.6")),
    (Decimal("100.4999"), Decimal("100.4999"), Decimal("22.2")),
    (Decimal("100.5000"), Decimal("100.5000"), Decimal("22.4")),
)

_COEFF_THRESHOLDS_DESC: tuple[tuple[Decimal, Decimal], ...] = tuple(
    (low, coeff) for low, _high, coeff in reversed(_COEFF_SEGMENTS_ASC)
)

_RANK_THRESHOLDS_DESC: tuple[tuple[float, str], ...] = (
    (100.5, "SSS+"),
    (100.0, "SSS"),
    (99.5, "SS+"),
    (99.0, "SS"),
    (98.0, "S+"),
    (97.0, "S"),
    (94.0, "AAA"),
    (90.0, "AA"),
    (80.0, "A"),
    (75.0, "BBB"),
    (70.0, "BB"),
    (60.0, "B"),
    (50.0, "C"),
    (0.0, "D"),
)


def _to_decimal(value: float | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _get_coeff_decimal(achievement: Decimal) -> Decimal:
    if achievement < Decimal("0"):
        raise ValueError(f"achievement must be >= 0, got {achievement}")
    effective = min(achievement, _MAX_ACC_DEC)
    for threshold, coeff in _COEFF_THRESHOLDS_DESC:
        if effective >= threshold:
            return coeff
    return Decimal("0.0")


def _calc_rating_decimal(ds: Decimal, achievement: Decimal) -> int:
    if ds < Decimal("0"):
        raise ValueError(f"ds must be >= 0, got {ds}")
    effective = min(achievement, _MAX_ACC_DEC)
    coeff = _get_coeff_decimal(effective)
    raw = ds * effective * coeff / _ONE_HUNDRED
    return int(raw.to_integral_value(rounding=ROUND_FLOOR))


def get_rating_coeff(achievement: float) -> float:
    """Return the official maimai DX rating coefficient for an achievement rate."""
    return float(_get_coeff_decimal(_to_decimal(achievement)))


def get_rank_label(achievement: float) -> str:
    """Return the official maimai DX rank grade label for an achievement rate."""
    if achievement < 0:
        raise ValueError(f"achievement must be >= 0, got {achievement}")
    for threshold, label in _RANK_THRESHOLDS_DESC:
        if achievement >= threshold:
            return label
    return "D"


def calc_chart_rating(ds: float, achievement: float) -> int:
    """Calculate the exact official integer Rating for a chart constant and achievement.

    Formula: `floor(ds * min(achievement, 100.5) * coeff(achievement) / 100)`.
    """
    return _calc_rating_decimal(_to_decimal(ds), _to_decimal(achievement))


def min_achievement_for_rating(ds: float, target_rating: int) -> float | None:
    """Return the lowest 4-decimal achievement needed to reach `target_rating` on `ds`.

    Returns `None` if even 100.5000% (SSS+) cannot reach `target_rating`.
    """
    ds_dec = _to_decimal(ds)
    if ds_dec < Decimal("0"):
        raise ValueError(f"ds must be >= 0, got {ds}")
    if target_rating <= 0:
        return 0.0
    if ds_dec == Decimal("0"):
        return None
    if _calc_rating_decimal(ds_dec, _MAX_ACC_DEC) < target_rating:
        return None

    target_dec = Decimal(target_rating)
    for low, high, coeff in _COEFF_SEGMENTS_ASC:
        if coeff == Decimal("0"):
            continue
        if _calc_rating_decimal(ds_dec, high) < target_rating:
            continue

        raw_needed = (target_dec * _ONE_HUNDRED) / (ds_dec * coeff)
        # Apply ceiling at 4 decimal places (0.0001%).
        candidate = (raw_needed / _ACC_QUANTUM).to_integral_value(
            rounding=ROUND_CEILING
        ) * _ACC_QUANTUM
        if candidate < low:
            candidate = low
        if candidate > high:
            continue
        if _calc_rating_decimal(ds_dec, candidate) >= target_rating:
            return float(candidate)
        bumped = candidate + _ACC_QUANTUM
        if bumped <= high and _calc_rating_decimal(ds_dec, bumped) >= target_rating:
            return float(bumped)

    return None


def calc_target_gains(
    ds: float,
    current_rating: int | None,
    floor_rating: int,
    *,
    current_achievement: float | None = None,
    targets: Sequence[tuple[str, float]] | None = None,
    min_gain: int = 1,
) -> list[RatingGainTarget]:
    """Calculate exact net Rating gains for hitting key target lines on `ds`.

    Uses `baseline = max(current_rating or 0, floor_rating)` so:
    - Charts already inside B50 measure `target_rating - current_rating`.
    - Unplayed or below-floor charts measure `target_rating - floor_rating`.
    """
    baseline = max(current_rating or 0, floor_rating)
    target_list = targets if targets is not None else DEFAULT_RATING_TARGETS
    results: list[RatingGainTarget] = []

    for label, target_acc in target_list:
        if current_achievement is not None and current_achievement >= target_acc:
            continue
        rating = calc_chart_rating(ds, target_acc)
        gain = rating - baseline
        if gain < min_gain:
            continue
        acc_delta = (
            round(target_acc - current_achievement, 4)
            if current_achievement is not None
            else None
        )
        results.append(
            RatingGainTarget(
                label=label,
                achievement=target_acc,
                rating=rating,
                gain=gain,
                acc_delta=acc_delta,
            )
        )

    return results


__all__ = [
    "B15_SIZE",
    "B35_SIZE",
    "B50_SIZE",
    "DEFAULT_RATING_TARGETS",
    "EXTENDED_RATING_TARGETS",
    "MAX_DS",
    "MAX_EFFECTIVE_ACHIEVEMENT",
    "MAX_TARGET_RATING",
    "SSSP_MULTIPLIER",
    "SSS_MULTIPLIER",
    "calc_chart_rating",
    "calc_target_gains",
    "get_rank_label",
    "get_rating_coeff",
    "min_achievement_for_rating",
]
