"""Unit tests for TalentTreeEngine, PeerB50Engine, and TierRecommenderEngine."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from maimai_recommender_mcp.data.rating import calc_chart_rating
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.engine import (
    MAX_PERSONAL_BIAS,
    MIN_PERSONAL_BIAS,
    PeerB50Engine,
    TalentTreeEngine,
    TierRecommenderEngine,
    format_tier_report_markdown,
    parse_peer_bucket,
)
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartNotes,
    PeerGroupMember,
    PlayerSnapshot,
    UserPrefs,
)


def _make_chart(
    uid: str,
    *,
    title: str | None = None,
    ds: float = 13.5,
    fit_diff: float | None = 13.5,
    is_new: bool = False,
    bpm: float = 160.0,
    tap: int = 400,
    hold: int = 60,
    slide: int = 80,
    touch: int = 20,
    brk: int = 20,
    global_avg: float = 99.5,
    std_dev: float = 0.5,
    cnt: int = 500,
    sss_rate: float = 0.45,
    sssp_rate: float = 0.25,
    tags: list[str] | None = None,
    level_label: str | None = None,
    genre: str | None = None,
) -> CanonicalChart:
    chart_type = "dx" if ":dx:" in uid else "sd"
    return CanonicalChart(
        chart_uid=uid,
        title=title or f"Song {uid}",
        chart_type=chart_type,  # type: ignore[arg-type]
        level_index=3,
        ds=ds,
        fit_diff=fit_diff,
        is_new=is_new,
        bpm=bpm,
        notes=ChartNotes(tap=tap, hold=hold, slide=slide, touch=touch, break_=brk),
        global_avg=global_avg,
        std_dev=std_dev,
        cnt=cnt,
        sss_rate=sss_rate,
        sssp_rate=sssp_rate,
        tags=tags or [],
        source_ids={"diving_fish": uid.split(":")[0]},
        level_label=level_label,
        genre=genre,
    )


def _make_score(
    uid: str,
    ds: float,
    acc: float,
    *,
    is_b15: bool = False,
    in_b50: bool = True,
) -> CanonicalScore:
    return CanonicalScore(
        chart_uid=uid,
        achievement=acc,
        official_rating=calc_chart_rating(ds, acc),
        is_b15=is_b15,
        in_b50=in_b50,
    )


def _build_specialist_dataset() -> tuple[list[CanonicalChart], PlayerSnapshot]:
    """Player who excels at Slide + high BPM + tag '星星', struggles at Tap + low BPM + tag '纵连'."""
    charts: list[CanonicalChart] = []
    scores: list[CanonicalScore] = []

    # 6 strong Slide + high BPM charts (B35)
    for i in range(6):
        uid = f"slide_{i}:dx:3"
        charts.append(
            _make_chart(
                uid,
                title=f"SlideStar {i}",
                ds=13.6,
                fit_diff=13.4,
                is_new=False,
                bpm=205.0,
                tap=300,
                hold=40,
                slide=200,
                touch=20,
                brk=20,
                global_avg=99.4,
                std_dev=0.45,
                tags=["星星", "高速"],
            )
        )
        scores.append(_make_score(uid, 13.6, 100.55, is_b15=False, in_b50=True))

    # 6 weak high-Tap + low BPM + high-notes charts (B35)
    for i in range(6):
        uid = f"tap_{i}:sd:3"
        charts.append(
            _make_chart(
                uid,
                title=f"TapJack {i}",
                ds=13.5,
                fit_diff=13.6,
                is_new=False,
                bpm=125.0,
                tap=820,
                hold=40,
                slide=30,
                touch=0,
                brk=30,
                global_avg=99.8,
                std_dev=0.4,
                tags=["纵连", "耐力"],
            )
        )
        scores.append(_make_score(uid, 13.5, 99.0, is_b15=False, in_b50=True))

    # 4 neutral B15 charts with slightly lower ratings so B15 lags B35
    for i in range(4):
        uid = f"new_{i}:dx:3"
        charts.append(
            _make_chart(
                uid,
                title=f"NewSong {i}",
                ds=13.1,
                fit_diff=13.1,
                is_new=True,
                bpm=160.0,
                tap=350,
                hold=100,
                slide=70,
                touch=50,
                brk=20,
                global_avg=99.5,
                std_dev=0.5,
            )
        )
        scores.append(_make_score(uid, 13.1, 99.8, is_b15=True, in_b50=True))

    b35_scores = [s for s in scores if not s.is_b15]
    b15_scores = [s for s in scores if s.is_b15]
    snapshot = PlayerSnapshot(
        account_key="diving_fish:tester",
        source="diving_fish",
        display_name="tester",
        total_rating=sum(s.official_rating for s in scores),
        b35_rating=sum(s.official_rating for s in b35_scores),
        b15_rating=sum(s.official_rating for s in b15_scores),
        b35_floor=min(s.official_rating for s in b35_scores),
        b15_floor=min(s.official_rating for s in b15_scores),
        scores=scores,
        b35_uids=[s.chart_uid for s in b35_scores],
        b15_uids=[s.chart_uid for s in b15_scores],
        is_full_records=True,
    )
    return charts, snapshot


# ----------------------------------------------------------------------
# TalentTreeEngine & personal_diff tests
# ----------------------------------------------------------------------


def test_talent_tree_7_axes_and_strength_weakness_detection() -> None:
    charts, snapshot = _build_specialist_dataset()
    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, charts)
    report = profile.report

    assert len(report.dimensions) == 7
    dim_map = {d.key: d for d in report.dimensions}
    assert set(dim_map) == {
        "tap",
        "slide",
        "hold_touch",
        "break",
        "notes",
        "bpm_fast",
        "bpm_slow_mid",
    }
    assert dim_map["break"].label == "绝赞密度 (Break)"

    # Slide & fast BPM should be clearly above neutral 50; Tap & notes clearly below 50.
    assert dim_map["slide"].score > 65.0
    assert dim_map["bpm_fast"].score > 65.0
    assert dim_map["tap"].score < 40.0
    assert dim_map["notes"].score < 40.0
    assert dim_map["bpm_slow_mid"].score < 45.0

    # BPM axis sample counts strictly match charts contributing to each axis.
    assert dim_map["bpm_fast"].sample_count == 6
    assert dim_map["bpm_slow_mid"].sample_count == 10

    # BPM soft-triplet sub-biases diverge in opposite directions.
    assert profile.bpm_high_bias > 0.1
    assert profile.bpm_low_bias < -0.1

    # Layer 2 community tags captured accurately.
    assert profile.tag_biases["星星"] > 0.1
    assert profile.tag_biases["纵连"] < -0.1

    assert "星星" in report.strengths
    assert "高速爆发" in report.strengths
    assert "点击" in report.weaknesses
    assert "纵连" in report.weaknesses

    # B50 diagnostics & empty slot fields populated without downgrading floors.
    assert report.b35_floor > 0
    assert report.b15_floor > 0
    assert report.b35_count == 12
    assert report.b15_count == 4
    assert report.b35_empty_slots == 23
    assert report.b15_empty_slots == 11
    assert report.slot_fill_notice is not None and "23 空槽" in report.slot_fill_notice and "11 空槽" in report.slot_fill_notice
    assert report.b35_median >= report.b35_floor
    assert report.top15_avg_ds > 13.0
    assert report.avg_fit_diff is not None
    assert any("B15" in note and "B35" in note for note in report.notes)


def test_personal_diff_direction_clamping_and_tag_fusion() -> None:
    charts, snapshot = _build_specialist_dataset()
    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, charts)

    # Chart matching strength (no tags -> 100% Layer 1 fallback).
    easy_for_me = _make_chart(
        "cand_easy:dx:3",
        ds=13.8,
        fit_diff=13.5,
        bpm=210.0,
        tap=250,
        hold=30,
        slide=220,
        touch=20,
        brk=15,
        tags=[],
    )
    # Same ds & fit_diff, matching weakness (high tap + low BPM + high notes, no tags).
    hard_for_me = _make_chart(
        "cand_hard:sd:3",
        ds=13.8,
        fit_diff=13.5,
        bpm=120.0,
        tap=850,
        hold=30,
        slide=20,
        touch=0,
        brk=25,
        tags=[],
    )
    # Same strength chart WITH matching community tag -> fused 0.55*L1 + 0.45*L2 (no double count).
    easy_with_tag = easy_for_me.model_copy(update={"chart_uid": "cand_easy_tag:dx:3", "tags": ["星星", "高速"]})

    r_easy = engine.personal_diff(easy_for_me, profile)
    r_hard = engine.personal_diff(hard_for_me, profile)
    r_easy_tag = engine.personal_diff(easy_with_tag, profile)

    assert r_easy.bias_user > 0
    assert r_easy.layer2_bias == 0.0
    expected_easy = max(MIN_PERSONAL_BIAS, min(MAX_PERSONAL_BIAS, r_easy.layer1_bias))
    assert r_easy.bias_user == pytest.approx(expected_easy, abs=1e-3)
    assert r_easy.personal_diff < r_easy.base_diff
    assert r_easy.personal_dividend > r_easy.inflate_bonus

    assert r_hard.bias_user < 0
    assert r_hard.personal_diff > r_hard.base_diff
    assert r_hard.personal_dividend < r_hard.inflate_bonus

    # R-04: Layer 2 fuses with 0.55*L1 + 0.45*L2 (strictly NOT double-counted L1 + L2).
    assert r_easy_tag.layer2_bias > 0
    expected_fused = max(
        MIN_PERSONAL_BIAS,
        min(MAX_PERSONAL_BIAS, 0.55 * r_easy_tag.layer1_bias + 0.45 * r_easy_tag.layer2_bias),
    )
    assert r_easy_tag.bias_user == pytest.approx(expected_fused, abs=2e-3)
    assert r_easy_tag.bias_user < r_easy_tag.layer1_bias + r_easy_tag.layer2_bias

    # R-04: overlapping L1 tag (e.g. 星星谱) is downweighted to 0.5x inside L2.
    profile.tag_biases["星星谱"] = 0.40
    profile.tag_biases["交互"] = 0.10
    mixed_tags_chart = easy_for_me.model_copy(update={"chart_uid": "mixed_tags:dx:3", "tags": ["星星谱", "交互"]})
    r_mixed = engine.personal_diff(mixed_tags_chart, profile)
    expected_l2 = (0.5 * 0.40 + 1.0 * 0.10) / 1.5
    assert r_mixed.layer2_bias == pytest.approx(expected_l2, abs=1e-3)

    # R-04: solo overlapping L1 tag must NOT cancel out its 0.5x downweight (share = 0.225, NOT 0.45).
    neutral_chart = easy_for_me.model_copy(update={"chart_uid": "solo_overlap:dx:3", "tags": ["星星谱"]})
    profile_saved_dims = dict(profile.dimension_biases)
    profile_saved_bpm = (profile.bpm_high_bias, profile.bpm_mid_bias, profile.bpm_low_bias)
    profile.dimension_biases = {k: 0.05 for k in profile.dimension_biases}
    profile.bpm_high_bias = profile.bpm_mid_bias = profile.bpm_low_bias = 0.05
    r_solo_overlap = engine.personal_diff(neutral_chart, profile)
    expected_solo_fused = 0.775 * r_solo_overlap.layer1_bias + 0.225 * 0.40
    assert r_solo_overlap.layer1_bias != pytest.approx(0.40, abs=1e-2)
    assert r_solo_overlap.layer2_bias == pytest.approx(0.40, abs=1e-3)
    assert r_solo_overlap.bias_user == pytest.approx(expected_solo_fused, abs=2e-3)
    profile.tag_biases["交互"] = 0.40
    r_solo_non_overlap = engine.personal_diff(
        neutral_chart.model_copy(update={"tags": ["交互"]}),
        profile,
    )
    expected_non_overlap_fused = 0.55 * r_solo_non_overlap.layer1_bias + 0.45 * 0.40
    assert r_solo_non_overlap.bias_user == pytest.approx(expected_non_overlap_fused, abs=2e-3)
    assert r_solo_overlap.bias_user < r_solo_non_overlap.bias_user - 0.05
    profile.dimension_biases = profile_saved_dims
    profile.bpm_high_bias, profile.bpm_mid_bias, profile.bpm_low_bias = profile_saved_bpm
    profile.tag_biases["交互"] = 0.10

    # ds_bracket separates Basic/Adv (<=7.9) from Lv.8-10 (8.0-10.9).
    from maimai_recommender_mcp.engine.talent_tree import ds_bracket

    assert ds_bracket(7.9) == "<=7.9"
    assert ds_bracket(8.0) == "8.0-10.9"
    assert ds_bracket(10.9) == "8.0-10.9"
    assert ds_bracket(11.0) == "11.0-12.9"

    # Extreme biases must clamp strictly inside [-0.8, +0.8].
    profile.dimension_biases = {k: 5.0 for k in profile.dimension_biases}
    profile.bpm_high_bias = 5.0
    profile.bpm_mid_bias = 5.0
    profile.bpm_low_bias = 5.0
    profile.tag_biases = {"星星": 5.0}
    r_max = engine.personal_diff(easy_with_tag, profile)
    assert r_max.bias_user == MAX_PERSONAL_BIAS
    assert r_max.personal_diff == pytest.approx(13.5 - MAX_PERSONAL_BIAS, abs=1e-3)

    profile.dimension_biases = {k: -5.0 for k in profile.dimension_biases}
    profile.bpm_high_bias = -5.0
    profile.bpm_mid_bias = -5.0
    profile.bpm_low_bias = -5.0
    profile.tag_biases = {"纵连": -5.0}
    extreme_weak = hard_for_me.model_copy(update={"tags": ["纵连"]})
    r_min = engine.personal_diff(extreme_weak, profile)
    assert r_min.bias_user == MIN_PERSONAL_BIAS
    assert r_min.personal_diff == pytest.approx(13.5 - MIN_PERSONAL_BIAS, abs=1e-3)


def test_bpm_soft_triplet_partition_of_unity_and_no_dead_zone() -> None:
    from maimai_recommender_mcp.engine.talent_tree import bpm_soft_triplet_weights

    anchors = (140.0, 170.0, 200.0)
    for bpm in (95.0, 125.0, 140.0, 145.0, 155.0, 162.5, 170.0, 179.0, 185.0, 195.0, 200.0, 230.0):
        w_l, w_m, w_h = bpm_soft_triplet_weights(bpm, anchors)
        assert w_l >= 0.0 and w_m >= 0.0 and w_h >= 0.0
        assert (w_l + w_m + w_h) == pytest.approx(1.0, abs=1e-9)
    assert bpm_soft_triplet_weights(170.0, anchors) == (0.0, 1.0, 0.0)
    assert bpm_soft_triplet_weights(155.0, anchors) == pytest.approx((0.5, 0.5, 0.0))
    assert bpm_soft_triplet_weights(185.0, anchors) == pytest.approx((0.0, 0.5, 0.5))


def test_explain_chart_fit_uses_strictly_official_ds_for_rating() -> None:
    charts, snapshot = _build_specialist_dataset()
    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, charts)

    # Huge gap between official ds (13.8), fit_diff (13.3), and personal_diff (~12.x).
    chart = _make_chart(
        "official_check:dx:3",
        title="OfficialCheck",
        ds=13.8,
        fit_diff=13.3,
        is_new=False,
        bpm=210.0,
        tap=260,
        hold=30,
        slide=210,
        touch=20,
        brk=20,
        tags=["星星"],
    )
    fit = engine.explain_chart_fit(chart, snapshot, profile)

    assert fit.ds == 13.8
    assert fit.fit_diff == 13.3
    assert fit.personal_diff < fit.fit_diff
    assert fit.personal_dividend > 0.5

    # Verify EVERY returned RatingGainTarget matches official ds=13.8 exactly!
    for gain in fit.target_gains:
        expected_rating = calc_chart_rating(13.8, gain.achievement)
        assert gain.rating == expected_rating
        assert gain.gain == expected_rating - snapshot.b35_floor


def test_talent_tree_std_dev_floor_prevents_blowup() -> None:
    chart = _make_chart("tiny_std:dx:3", global_avg=99.0, std_dev=0.05)
    score = _make_score("tiny_std:dx:3", 13.5, 99.6)
    engine = TalentTreeEngine()
    # denom must floor at 0.3, so (99.6 - 99.0) / 0.3 = 2.0 (NOT 12.0!)
    assert engine.compute_overperform(score, chart) == pytest.approx(2.0, abs=1e-6)


# ----------------------------------------------------------------------
# TierRecommenderEngine step-ladder & per-tier tests
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current_rating", "floor_rating", "d_top15", "goal", "expected_stage", "low_range", "high_range"),
    [
        (10000, 190, 10.5, 15000, 11000, (10.2, 10.6), (11.1, 11.4)),
        (13000, 255, 12.8, 15000, 13650, (12.3, 12.7), (13.2, 13.5)),
        (14200, 280, 13.5, 15000, 14660, (13.2, 13.4), (13.7, 13.8)),
    ],
)
def test_step_ladder_humanized_ranges(
    current_rating: int,
    floor_rating: int,
    d_top15: float,
    goal: int,
    expected_stage: int,
    low_range: tuple[float, float],
    high_range: tuple[float, float],
) -> None:
    rec_engine = TierRecommenderEngine()
    goal_out, stage_out, notice, ds_low, ds_high = rec_engine.compute_step_ladder(
        current_rating=current_rating,
        floor_rating=floor_rating,
        d_top15=d_top15,
        target_rating=goal,
        aggression="balanced",
    )

    assert goal_out == goal
    assert stage_out == expected_stage
    if goal - current_rating > 1000:
        assert notice is not None and str(stage_out) in notice
    elif stage_out < goal:
        assert notice is not None and str(stage_out) in notice
    else:
        assert notice is None
    assert low_range[0] <= ds_low <= low_range[1], f"ds_low={ds_low} outside {low_range}"
    assert high_range[0] <= ds_high <= high_range[1], f"ds_high={ds_high} outside {high_range}"


def test_step_ladder_smooth_continuity_and_high_rating() -> None:
    rec_engine = TierRecommenderEngine()
    res_11999 = rec_engine.compute_step_ladder(
        current_rating=11999, floor_rating=235, d_top15=11.8, target_rating=15000
    )
    res_12000 = rec_engine.compute_step_ladder(
        current_rating=12000, floor_rating=235, d_top15=11.8, target_rating=15000
    )
    res_12001 = rec_engine.compute_step_ladder(
        current_rating=12001, floor_rating=235, d_top15=11.8, target_rating=15000
    )
    # Zero single-point discontinuity across 12000 boundary.
    assert abs(res_11999[1] - res_12000[1]) <= 2
    assert abs(res_12000[1] - res_12001[1]) <= 2
    assert abs(res_11999[3] - res_12001[3]) <= 0.1
    assert abs(res_11999[4] - res_12001[4]) <= 0.1

    # 15200 -> 16000 decomposes smoothly with stage step ~250–350 (NOT 800!).
    _g, stage, notice, _lo, _hi = rec_engine.compute_step_ladder(
        current_rating=15200, floor_rating=302, d_top15=14.3, target_rating=16000
    )
    assert 250 <= (stage - 15200) <= 350
    assert notice is not None and str(stage) in notice


def test_high_ds_adaptive_dist_recall_and_extended_stretch_targets() -> None:
    charts, snapshot = _build_specialist_dataset()
    # Two 14.6 charts: both have tiny 1% SSS+ rate noise, but c_high_ss has much better SS/S+ rate in dist.
    c_noisy_sssp = _make_chart(
        "h146_noisy:dx:3",
        title="NoisySSSP",
        ds=14.6,
        fit_diff=14.6,
        sss_rate=0.02,
        sssp_rate=0.015,
        cnt=500,
    ).model_copy(update={"dist": [0, 0, 0, 0, 0, 0, 0, 0, 82, 10, 5, 1, 0.5, 1.5]})
    c_good_ss = _make_chart(
        "h146_good_ss:dx:3",
        title="GoodSS",
        ds=14.6,
        fit_diff=14.6,
        sss_rate=0.03,
        sssp_rate=0.005,
        cnt=500,
    ).model_copy(update={"dist": [0, 0, 0, 0, 0, 0, 0, 0, 20, 30, 30, 16, 3.5, 0.5]})
    charts.extend([c_noisy_sssp, c_good_ss])

    rec_engine = TierRecommenderEngine()
    report = rec_engine.recommend(
        snapshot,
        charts,
        strategy="custom",
        ds_min=14.6,
        ds_max=14.6,
        pool="b35",
        recall_size=1,
        per_tier_limit=1,
    )
    assert report.tiers
    top = report.tiers[0].recommendations[0]
    assert top.chart_uid == "h146_good_ss:dx:3"
    assert any("自适应召回" in n for n in report.notes)
    # High/stretch tier includes extended S+ / SS target gains.
    labels = [g.label for g in top.target_gains]
    assert "S+" in labels and "SS" in labels


def test_version_transition_is_b15_mismatch_note_and_removed_chart_exclusion() -> None:
    charts, snapshot = _build_specialist_dataset()
    # Flip is_new on one chart (simulating a major CN version rotation) and soft-delete a 13.7 chart.
    rotated = [
        c.model_copy(update={"is_new": True}) if c.chart_uid == "slide_0:dx:3" else c
        for c in charts
    ]
    removed = _make_chart("removed_137:dx:3", ds=13.7, sssp_rate=0.99).model_copy(
        update={"is_removed": True}
    )
    rotated.append(removed)

    talent_engine = TalentTreeEngine()
    profile = talent_engine.build_profile(snapshot, rotated)
    assert any("换代池归属变化" in n and "sync_player_data" in n for n in profile.report.notes)

    rec_engine = TierRecommenderEngine(talent_engine)
    rec = rec_engine.recommend(
        snapshot, rotated, profile=profile, strategy="custom", ds_min=13.7, ds_max=13.7, pool="b35"
    )
    rec_uids = {r.chart_uid for t in rec.tiers for r in t.recommendations}
    assert "removed_137:dx:3" not in rec_uids


def test_step_ladder_aggression_modes_monotonic() -> None:
    rec_engine = TierRecommenderEngine()
    _, _, _, c_low, c_high = rec_engine.compute_step_ladder(
        current_rating=13000, floor_rating=255, d_top15=12.8, target_rating=15000, aggression="conservative"
    )
    _, _, _, b_low, b_high = rec_engine.compute_step_ladder(
        current_rating=13000, floor_rating=255, d_top15=12.8, target_rating=15000, aggression="balanced"
    )
    _, _, _, a_low, a_high = rec_engine.compute_step_ladder(
        current_rating=13000, floor_rating=255, d_top15=12.8, target_rating=15000, aggression="aggressive"
    )

    assert c_low <= b_low <= a_low
    assert c_high < b_high < a_high

    _, _, _, s_low, s_high = rec_engine.compute_step_ladder(
        current_rating=13000,
        floor_rating=255,
        d_top15=12.8,
        target_rating=15000,
        aggression="balanced",
        focus="stretch",
    )
    assert s_low > b_low and s_high > b_high


def test_per_tier_independence_and_personal_rerank() -> None:
    charts, snapshot = _build_specialist_dataset()
    # Add 10 ultra-high SSS+ rate 13.5 charts and 3 charts at 13.7 (including weak & strong).
    for i in range(10):
        charts.append(
            _make_chart(
                f"low_{i}:dx:3",
                title=f"Easy135_{i}",
                ds=13.5,
                fit_diff=13.2,
                sssp_rate=0.95,
                sss_rate=0.99,
            )
        )
    # Weak-matched chart has HIGHER SSS+ rate than strong-matched chart at 13.7.
    charts.append(
        _make_chart(
            "t137_weak:sd:3",
            title="Weak137",
            ds=13.7,
            fit_diff=13.5,
            bpm=125.0,
            tap=820,
            hold=30,
            slide=20,
            touch=0,
            brk=25,
            sssp_rate=0.60,
            sss_rate=0.80,
            tags=["纵连"],
        )
    )
    charts.append(
        _make_chart(
            "t137_strong:dx:3",
            title="Strong137",
            ds=13.7,
            fit_diff=13.5,
            bpm=205.0,
            tap=280,
            hold=30,
            slide=210,
            touch=20,
            brk=20,
            sssp_rate=0.45,
            sss_rate=0.70,
            tags=["星星"],
        )
    )
    # Utage and low-cnt charts must be excluded.
    charts.append(_make_chart("utage_1:dx:3", ds=13.7, fit_diff=13.0, sssp_rate=0.99, genre="宴会場"))
    charts.append(_make_chart("rare_1:dx:3", ds=13.7, fit_diff=13.0, sssp_rate=0.99, cnt=5))

    talent_engine = TalentTreeEngine()
    profile = talent_engine.build_profile(snapshot, charts)
    rec_engine = TierRecommenderEngine(talent_engine)

    report = rec_engine.recommend(
        snapshot,
        charts,
        profile=profile,
        strategy="custom",
        ds_min=13.5,
        ds_max=13.7,
        pool="b35",
        per_tier_limit=3,
        recall_size=15,
        min_cnt=30,
    )

    tiers_by_ds = {t.ds: t for t in report.tiers}
    assert 13.7 in tiers_by_ds and 13.5 in tiers_by_ds

    # Low ds (13.5) never crowds out 13.7.
    assert len(tiers_by_ds[13.5].recommendations) == 3
    recs_137 = tiers_by_ds[13.7].recommendations
    assert [r.chart_uid for r in recs_137] == ["t137_strong:dx:3", "t137_weak:sd:3"]
    assert recs_137[0].personal_diff < recs_137[1].personal_diff

    # Every recommended chart's gain matches official ds strictly.
    for tier in report.tiers:
        for rec in tier.recommendations:
            for g in rec.target_gains:
                assert g.rating == calc_chart_rating(rec.ds, g.achievement)

    # Markdown output includes key headers and role tags.
    md = format_tier_report_markdown(report)
    assert "【13.7 档】" in md
    assert "Strong137" in md


def test_patch_anti_weakness_and_blacklist_modes() -> None:
    charts, snapshot = _build_specialist_dataset()
    # Add a patchable chart at 100.20% (in 99.0..100.4999%) and an unplayed chart.
    patch_chart = _make_chart("patch_me:dx:3", title="PatchMe", ds=13.7, fit_diff=13.5, sssp_rate=0.50)
    blocked_chart = _make_chart("blocked_me:dx:3", title="HateThis", ds=13.7, fit_diff=13.0, sssp_rate=0.90)
    blocked_tag_chart = _make_chart(
        "blocked_tag:dx:3", title="BadTag", ds=13.7, fit_diff=13.0, sssp_rate=0.90, tags=["尾杀"]
    )
    weak_friendly = _make_chart(
        "weak_train:sd:3",
        title="WeakTrain",
        ds=13.7,
        fit_diff=13.6,
        bpm=125.0,
        tap=820,
        hold=30,
        slide=20,
        touch=0,
        brk=25,
        tags=["纵连"],
        sssp_rate=0.55,
    )
    weak_trap = _make_chart(
        "weak_trap:sd:3",
        title="WeakTrap",
        ds=13.7,
        fit_diff=14.3,  # harsh trap (> ds + 0.35)
        bpm=125.0,
        tap=820,
        hold=30,
        slide=20,
        touch=0,
        brk=25,
        tags=["纵连"],
        sssp_rate=0.60,
    )
    charts.extend([patch_chart, blocked_chart, blocked_tag_chart, weak_friendly, weak_trap])
    snapshot.scores.append(_make_score("patch_me:dx:3", 13.7, 100.20, is_b15=False, in_b50=False))

    talent_engine = TalentTreeEngine()
    profile = talent_engine.build_profile(snapshot, charts)
    rec_engine = TierRecommenderEngine(talent_engine)
    prefs = UserPrefs(
        account_key=snapshot.account_key,
        blocked_charts=["blocked_me:dx:3"],
        blocked_tags=["尾杀"],
    )

    patch_report = rec_engine.recommend(
        snapshot,
        charts,
        profile=profile,
        prefs=prefs,
        strategy="custom",
        ds_min=13.7,
        ds_max=13.7,
        pool="b35",
        focus="patch",
    )
    patch_uids = [r.chart_uid for t in patch_report.tiers for r in t.recommendations]
    assert patch_uids == ["patch_me:dx:3"]
    assert patch_report.tiers[0].recommendations[0].is_patch is True

    anti_report = rec_engine.recommend(
        snapshot,
        charts,
        profile=profile,
        prefs=prefs,
        strategy="custom",
        ds_min=13.7,
        ds_max=13.7,
        pool="b35",
        focus="anti_weakness",
    )
    anti_uids = [r.chart_uid for t in anti_report.tiers for r in t.recommendations]
    assert "weak_train:sd:3" in anti_uids
    assert "weak_trap:sd:3" not in anti_uids
    assert "blocked_me:dx:3" not in anti_uids
    assert "blocked_tag:dx:3" not in anti_uids

    # Blacklist filtering also applies in normal mode.
    normal_report = rec_engine.recommend(
        snapshot,
        charts,
        profile=profile,
        prefs=prefs,
        strategy="custom",
        ds_min=13.7,
        ds_max=13.7,
        pool="b35",
    )
    normal_uids = {r.chart_uid for t in normal_report.tiers for r in t.recommendations}
    assert "blocked_me:dx:3" not in normal_uids
    assert "blocked_tag:dx:3" not in normal_uids


def test_pool_auto_floor_priority_and_balanced_fair_split() -> None:
    charts, snapshot = _build_specialist_dataset()
    # Add abundant B35 and fewer B15 charts at 13.7.
    for i in range(10):
        charts.append(_make_chart(f"b35_cand_{i}:dx:3", ds=13.7, is_new=False, sssp_rate=0.80 - i * 0.01))
    for i in range(2):
        charts.append(_make_chart(f"b15_cand_{i}:dx:3", ds=13.7, is_new=True, sssp_rate=0.40 - i * 0.01))

    rec_engine = TierRecommenderEngine()

    # Case 1: B15 floor (275) < B35 floor (280) - 2 -> prioritize b15.
    snap_b15_lag = snapshot.model_copy(update={"b35_floor": 280, "b15_floor": 275})
    r_b15 = rec_engine.recommend(
        snap_b15_lag, charts, strategy="custom", ds_min=13.7, ds_max=13.7, pool="auto", per_tier_limit=4
    )
    assert r_b15.effective_pool == "b15"
    assert all(rec.pool == "b15" for t in r_b15.tiers for rec in t.recommendations)
    assert "auto→B15" in format_tier_report_markdown(r_b15)

    # Case 2: B35 floor (270) < B15 floor (285) - 2 -> prioritize b35.
    snap_b35_lag = snapshot.model_copy(update={"b35_floor": 270, "b15_floor": 285})
    r_b35 = rec_engine.recommend(
        snap_b35_lag, charts, strategy="custom", ds_min=13.7, ds_max=13.7, pool="auto", per_tier_limit=4
    )
    assert r_b35.effective_pool == "b35"
    assert all(rec.pool == "b35" for t in r_b35.tiers for rec in t.recommendations)

    # Case 3: Balanced floors (|280 - 279| <= 2) -> both pools fairly represented despite B35 volume.
    snap_bal = snapshot.model_copy(update={"b35_floor": 280, "b15_floor": 279})
    r_bal = rec_engine.recommend(
        snap_bal, charts, strategy="custom", ds_min=13.7, ds_max=13.7, pool="auto", per_tier_limit=5
    )
    assert r_bal.effective_pool == "all"
    pools_137 = [rec.pool for rec in r_bal.tiers[0].recommendations]
    assert "b15" in pools_137 and "b35" in pools_137


# ----------------------------------------------------------------------
# PeerB50Engine L1 / L2 / L3 tests
# ----------------------------------------------------------------------


def test_peer_bucket_parsing() -> None:
    assert parse_peer_bucket(None, 14230) == (14000, 14500)
    assert parse_peer_bucket("auto", 14500) == (14500, 15000)
    assert parse_peer_bucket("14000-14500", 12000) == (14000, 14500)
    assert parse_peer_bucket("13500_14000", 12000) == (13500, 14000)
    with pytest.raises(ValueError):
        parse_peer_bucket("invalid", 14000)


def test_peer_b50_l1_fallback_and_user_status_annotations() -> None:
    # Target bucket 14000-14500 -> low/50 = 280 -> min achievable SSS+ ds is 12.5 (12.4 caps at 279).
    c_too_low = _make_chart("b35_low:dx:3", ds=12.4, is_new=False, cnt=99999, sssp_rate=0.95, sss_rate=0.99)
    c_too_low_14500 = _make_chart("b35_128:sd:3", ds=12.8, is_new=False, cnt=99999, sssp_rate=0.95, sss_rate=0.99)
    c_in_b50 = _make_chart("b35_a:dx:3", ds=13.0, is_new=False, cnt=5000, sssp_rate=0.55, sss_rate=0.80)
    c_patch = _make_chart("b35_b:dx:3", ds=13.0, is_new=False, cnt=4500, sssp_rate=0.50, sss_rate=0.75)
    c_unplayed = _make_chart("b15_a:dx:3", ds=13.1, is_new=True, cnt=4000, sssp_rate=0.60, sss_rate=0.85)
    charts = [c_too_low, c_too_low_14500, c_in_b50, c_patch, c_unplayed]

    s_b50 = _make_score("b35_a:dx:3", 13.0, 100.5, is_b15=False, in_b50=True)
    s_patch = _make_score("b35_b:dx:3", 13.0, 99.6, is_b15=False, in_b50=False)
    snapshot = PlayerSnapshot(
        account_key="diving_fish:p1",
        source="diving_fish",
        total_rating=14200,
        b35_floor=275,
        b15_floor=270,
        scores=[s_b50, s_patch],
        b35_uids=["b35_a:dx:3"],
        b15_uids=[],
    )

    engine = PeerB50Engine()
    report = engine.get_peer_b50_reference(snapshot, charts, target_rating_bucket="14000-14500")

    assert report.target_bucket == "14000-14500"
    assert "L1_global_fallback" in report.source_layers_used
    assert len(report.b35_entries) == 3
    assert len(report.b15_entries) == 1
    assert all(calc_chart_rating(e.ds, 100.5) >= 280 for e in report.b35_entries + report.b15_entries)
    assert "b35_low:dx:3" not in {e.chart_uid for e in report.b35_entries}

    # Regression for 14500-15000: low/50 = 290 -> 12.8 caps at 288 and must be excluded.
    report_14500 = engine.get_peer_b50_reference(snapshot, charts, target_rating_bucket="14500-15000")
    assert all(calc_chart_rating(e.ds, 100.5) >= 290 for e in report_14500.b35_entries + report_14500.b15_entries)
    assert "b35_128:sd:3" not in {e.chart_uid for e in report_14500.b35_entries}

    b35_by_uid = {e.chart_uid: e for e in report.b35_entries}
    assert b35_by_uid["b35_a:dx:3"].user_status == "in_b50"
    assert b35_by_uid["b35_b:dx:3"].user_status == "played_patchable"
    assert b35_by_uid["b35_b:dx:3"].target_gains
    assert report.b15_entries[0].user_status == "unplayed"
    assert report.b15_entries[0].source_layer == "L1"


def test_peer_b50_l2_aggregation_and_l3_snapshot_fusion(tmp_path: Path) -> None:
    store = SQLiteStore(":memory:")
    c1 = _make_chart("100:dx:3", ds=13.5, is_new=False)
    c2 = _make_chart("200:dx:3", ds=13.4, is_new=True)
    c3 = _make_chart("300:sd:3", ds=13.6, is_new=False)
    charts = [c1, c2, c3]

    # Configure 2 L2 peers inside 14000-14500 bucket.
    store.add_peer(PeerGroupMember(peer_id="p1", provider="diving_fish", account="alice", last_rating=14200))
    store.add_peer(PeerGroupMember(peer_id="p2", provider="diving_fish", account="bob", last_rating=14450))
    store.save_peer_bests(
        "p1",
        [
            _make_score("100:dx:3", 13.5, 100.60, is_b15=False),
            _make_score("200:dx:3", 13.4, 100.50, is_b15=True),
        ],
        last_rating=14200,
    )
    store.save_peer_bests(
        "p2",
        [
            _make_score("100:dx:3", 13.5, 100.40, is_b15=False),
        ],
        last_rating=14450,
    )

    # Also write an L3 static JSON snapshot for 14000_14500.
    snap_dir = tmp_path / "peer_snapshots"
    snap_dir.mkdir()
    (snap_dir / "14000_14500.json").write_text(
        json.dumps(
            {
                "bucket": "14000-14500",
                "sample_size": 100,
                "updated_at": "2026-12-25",
                "b35_freq": [
                    {"chart_uid": "100:dx:3", "freq": 0.60, "median_acc": 100.55},
                    {"chart_uid": "300:sd:3", "freq": 0.45, "median_acc": 100.40},
                ],
                "b15_freq": [
                    {"chart_uid": "200:dx:3", "freq": 0.70, "median_acc": 100.52},
                ],
            }
        ),
        encoding="utf-8",
    )

    snapshot = PlayerSnapshot(
        account_key="diving_fish:me",
        source="diving_fish",
        total_rating=14100,
        b35_floor=280,
        b15_floor=275,
        scores=[],
    )

    engine = PeerB50Engine(store=store, peer_snapshots_dir=snap_dir)
    report = engine.get_peer_b50_reference(snapshot, charts, target_rating_bucket="14000-14500")

    assert "L2_peer_groups" in report.source_layers_used
    assert "L3_snapshot" in report.source_layers_used
    assert "L1_global_fallback" not in report.source_layers_used
    assert report.peer_group_count == 2
    assert report.snapshot_sample_size == 100

    b35_map = {e.chart_uid: e for e in report.b35_entries}
    # 100:dx:3 appears in both L2 (freq=1.0, med=100.50) and L3 (freq=0.60, med=100.55).
    assert b35_map["100:dx:3"].source_layer == "hybrid"
    assert b35_map["100:dx:3"].freq == pytest.approx((2 * 1.0 + 100 * 0.60) / 102, abs=1e-3)
    # 300:sd:3 comes purely from L3.
    assert b35_map["300:sd:3"].source_layer == "L3"
    assert b35_map["300:sd:3"].freq == 0.45

    assert report.b15_entries[0].chart_uid == "200:dx:3"
    assert report.b15_entries[0].source_layer == "hybrid"
    store.close()


def test_peer_b50_narrow_bucket_excludes_distant_peer_and_reports_range() -> None:
    store = SQLiteStore(":memory:")
    c_far = _make_chart("far_14500:dx:3", ds=13.5, is_new=False)
    c_near = _make_chart("near_14850:dx:3", ds=13.9, is_new=False)
    charts = [c_far, c_near]

    store.add_peer(PeerGroupMember(peer_id="p_far", provider="diving_fish", account="far", last_rating=14500))
    store.add_peer(PeerGroupMember(peer_id="p_near", provider="diving_fish", account="near", last_rating=14850))
    store.save_peer_bests("p_far", [_make_score("far_14500:dx:3", 13.5, 100.5)], last_rating=14500)
    store.save_peer_bests("p_near", [_make_score("near_14850:dx:3", 13.9, 100.5)], last_rating=14850)

    snapshot = PlayerSnapshot(
        account_key="diving_fish:me",
        source="diving_fish",
        total_rating=15100,
        b35_floor=300,
        b15_floor=298,
    )
    engine = PeerB50Engine(store=store)
    report = engine.get_peer_b50_reference(snapshot, charts, target_rating_bucket="15000-15200", pool="b35")

    uids = [e.chart_uid for e in report.b35_entries]
    assert "near_14850:dx:3" in uids
    assert "far_14500:dx:3" not in uids
    assert any("14850~14850" in note for note in report.notes)
    store.close()
