"""Tests for official `ds`-based maimai DX Rating calculation."""

from __future__ import annotations

import pytest

from maimai_recommender_mcp.data.rating import (
    B15_SIZE,
    B35_SIZE,
    B50_SIZE,
    DEFAULT_RATING_TARGETS,
    EXTENDED_RATING_TARGETS,
    MAX_DS,
    MAX_TARGET_RATING,
    SSSP_MULTIPLIER,
    SSS_MULTIPLIER,
    calc_chart_rating,
    calc_target_gains,
    get_rank_label,
    get_rating_coeff,
    min_achievement_for_rating,
)
from maimai_recommender_mcp.schema import CanonicalChart


@pytest.mark.parametrize(
    ("achievement", "expected_coeff"),
    [
        (101.0, 22.4),
        (100.5, 22.4),
        (100.4999, 22.2),
        (100.4998, 21.6),
        (100.0, 21.6),
        (99.9999, 21.4),
        (99.9998, 21.1),
        (99.5, 21.1),
        (99.0, 20.8),
        (98.9999, 20.6),
        (98.9998, 20.3),
        (98.0, 20.3),
        (97.0, 20.0),
        (96.9999, 17.6),
        (96.9998, 16.8),
        (94.0, 16.8),
        (90.0, 15.2),
        (80.0, 13.6),
        (79.9999, 12.8),
        (79.9998, 12.0),
        (75.0, 12.0),
        (70.0, 11.2),
        (60.0, 9.6),
        (50.0, 8.0),
        (40.0, 6.4),
        (30.0, 4.8),
        (20.0, 3.2),
        (10.0, 1.6),
        (9.9999, 0.0),
        (0.0, 0.0),
    ],
)
def test_rating_coeff_table(achievement: float, expected_coeff: float) -> None:
    assert get_rating_coeff(achievement) == expected_coeff


@pytest.mark.parametrize(
    ("ds", "achievement", "expected"),
    [
        (15.0, 100.5, 337),
        (15.0, 101.0, 337),  # capped at 100.5%
        (15.0, 100.0, 324),
        (14.0, 100.5, 315),
        (14.0, 100.4999, 312),
        (14.0, 100.0, 302),
        (13.8, 100.5, 310),
        (13.8, 100.4999, 307),
        (13.8, 100.0, 298),
        (13.7, 100.5, 308),
        (13.7, 100.0, 295),
        (13.6, 100.5, 306),
        (13.6, 100.0, 293),
        (13.0, 99.5, 272),
        (13.0, 99.0, 267),
        (13.0, 98.0, 258),
        (13.0, 97.0, 252),
        (13.0, 94.0, 205),
        (12.5, 100.0, 270),
        (10.0, 100.0, 216),
        (12.0, 80.0, 130),
        (12.0, 50.0, 48),
        (12.0, 9.5, 0),
    ],
)
def test_calc_chart_rating_exact(ds: float, achievement: float, expected: int) -> None:
    assert calc_chart_rating(ds, achievement) == expected


@pytest.mark.parametrize(
    ("achievement", "label"),
    [
        (101.0, "SSS+"),
        (100.5, "SSS+"),
        (100.4999, "SSS"),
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
        (49.9, "D"),
    ],
)
def test_get_rank_label(achievement: float, label: str) -> None:
    assert get_rank_label(achievement) == label


def test_min_achievement_for_rating_roundtrip() -> None:
    assert min_achievement_for_rating(13.8, 0) == 0.0
    assert min_achievement_for_rating(13.8, 311) is None  # max is 310
    assert min_achievement_for_rating(0.0, 1) is None

    for ds, target in [
        (14.5, 315),
        (14.0, 312),
        (14.0, 313),  # jumps to 100.5%
        (14.0, 302),
        (13.8, 310),
        (13.8, 307),
        (13.8, 298),
        (13.7, 295),
        (12.5, 270),
        (11.0, 200),
    ]:
        acc = min_achievement_for_rating(ds, target)
        assert acc is not None, f"expected achievable acc for ds={ds}, target={target}"
        assert calc_chart_rating(ds, acc) >= target
        if acc > 0.0:
            prev_acc = round(acc - 0.0001, 4)
            assert calc_chart_rating(ds, prev_acc) < target


def test_calc_target_gains_unplayed_and_patch() -> None:
    # Unplayed 13.7 with B35 floor 291: SSS=295 (+4), SSS+=308 (+17), SS+=287 (filtered out)
    unplayed = calc_target_gains(13.7, None, 291)
    assert [(t.label, t.rating, t.gain, t.acc_delta) for t in unplayed] == [
        ("SSS", 295, 4, None),
        ("SSS+", 308, 17, None),
    ]

    # High-ds 14.3 with floor 291: SS+ = floor(14.3*99.5*21.1/100) = 300 (+9) is included
    high_ds = calc_target_gains(14.3, None, 291)
    assert [t.label for t in high_ds] == ["SS+", "SSS", "SSS+"]
    assert high_ds[0].rating == 300
    assert high_ds[0].gain == 9

    # Played chart already in B50 at 100.28% (rating 296 on ds 13.7)
    patch = calc_target_gains(13.7, 296, 291, current_achievement=100.28)
    assert len(patch) == 1
    assert patch[0].label == "SSS+"
    assert patch[0].rating == 308
    assert patch[0].gain == 12
    assert patch[0].acc_delta == pytest.approx(0.22)

    # Already SSS+ yields no targets
    assert calc_target_gains(13.7, 308, 291, current_achievement=100.6) == []


def test_negative_inputs_raise() -> None:
    with pytest.raises(ValueError):
        calc_chart_rating(-1.0, 100.0)
    with pytest.raises(ValueError):
        calc_chart_rating(13.0, -0.5)
    with pytest.raises(ValueError):
        get_rating_coeff(-1.0)
    with pytest.raises(ValueError):
        get_rank_label(-1.0)
    with pytest.raises(ValueError):
        min_achievement_for_rating(-2.0, 200)


def test_single_source_of_truth_constants_and_dist_rates() -> None:
    assert B35_SIZE == 35
    assert B15_SIZE == 15
    assert B50_SIZE == 50
    assert MAX_DS == 16.0
    assert MAX_TARGET_RATING == 20000
    assert SSS_MULTIPLIER == pytest.approx(21.6)
    assert SSSP_MULTIPLIER == pytest.approx(22.512)
    assert DEFAULT_RATING_TARGETS == (("SS+", 99.5), ("SSS", 100.0), ("SSS+", 100.5))
    assert EXTENDED_RATING_TARGETS[0] == ("S+", 98.0)
    assert EXTENDED_RATING_TARGETS[1] == ("SS", 99.0)

    # 14-bucket dist: 0..8=D..S, 9=S+, 10=SS, 11=SS+, 12=SSS, 13=SSS+
    dist = [0, 0, 0, 0, 0, 0, 0, 0, 50, 20, 15, 10, 4, 1]
    chart = CanonicalChart(
        chart_uid="dist_test:dx:3",
        title="DistTest",
        chart_type="dx",
        level_index=3,
        ds=14.6,
        dist=dist,
    )
    assert chart.rank_or_above_rate(9) == pytest.approx(0.50)   # S+ and above
    assert chart.rank_or_above_rate(10) == pytest.approx(0.30)  # SS and above
    assert chart.rank_or_above_rate(13) == pytest.approx(0.01)  # SSS+ only

    no_dist = chart.model_copy(update={"dist": None})
    assert no_dist.rank_or_above_rate(9) is None
    short_dist = chart.model_copy(update={"dist": [1.0, 2.0]})
    assert short_dist.rank_or_above_rate(1) is None
    zero_dist = chart.model_copy(update={"dist": [0.0] * 14})
    assert zero_dist.rank_or_above_rate(9) is None
