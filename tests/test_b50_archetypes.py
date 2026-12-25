"""Golden multi-archetype B50 end-to-end verification suite (R-19: T-01 through T-08).

Constructs a realistic synthetic catalog spanning Lv.10–14+, SD & DX, full BPM spectrum
(120–225), and DXRating tags, then verifies 7-axis radar scores, level-fit weighting,
B50 enrichment dual signal, BPM soft-triplet decoupling, Layer 1/2 fusion, floor-priority
`pool="auto"`, empty slot notices, and B50-only vs Full-Records behavior across all 8
golden player archetypes.
"""

from __future__ import annotations

import math

import pytest

from maimai_recommender_mcp.data.rating import calc_chart_rating
from maimai_recommender_mcp.engine.talent_tree import (
    LEVEL_FIT_SIGMA,
    TalentTreeEngine,
    ds_bracket,
)
from maimai_recommender_mcp.engine.tier_recommender import (
    TierRecommenderEngine,
    format_tier_report_markdown,
)
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartNotes,
    PlayerSnapshot,
)


def _mk_chart(
    uid: str,
    *,
    title: str | None = None,
    chart_type: str | None = None,
    ds: float,
    fit_diff: float | None = None,
    is_new: bool = False,
    bpm: float,
    tap: int,
    hold: int,
    slide: int,
    touch: int,
    brk: int,
    global_avg: float = 99.3,
    std_dev: float = 0.5,
    cnt: int = 500,
    sss_rate: float = 0.45,
    sssp_rate: float = 0.25,
    tags: list[str] | None = None,
) -> CanonicalChart:
    ctype = chart_type or ("dx" if ":dx:" in uid else "sd")
    return CanonicalChart(
        chart_uid=uid,
        title=title or f"Chart {uid}",
        chart_type=ctype,  # type: ignore[arg-type]
        level_index=3,
        ds=ds,
        fit_diff=ds if fit_diff is None else fit_diff,
        is_new=is_new,
        bpm=bpm,
        notes=ChartNotes(
            tap=tap,
            hold=hold,
            slide=slide,
            touch=(0 if ctype == "sd" else touch),
            break_=brk,
        ),
        global_avg=global_avg,
        std_dev=std_dev,
        cnt=cnt,
        sss_rate=sss_rate,
        sssp_rate=sssp_rate,
        tags=tags or [],
        source_ids={"diving_fish": uid.split(":")[0]},
    )


def _mk_score(
    chart: CanonicalChart,
    acc: float,
    *,
    is_b15: bool | None = None,
    in_b50: bool = True,
) -> CanonicalScore:
    return CanonicalScore(
        chart_uid=chart.chart_uid,
        achievement=acc,
        official_rating=calc_chart_rating(chart.ds, acc),
        is_b15=chart.is_new if is_b15 is None else is_b15,
        in_b50=in_b50,
    )


def _build_snapshot(
    account_key: str,
    scores: list[CanonicalScore],
    *,
    is_full_records: bool = False,
    b35_uids: list[str] | None = None,
    b15_uids: list[str] | None = None,
) -> PlayerSnapshot:
    if b35_uids is None or b15_uids is None:
        b35_s = sorted((s for s in scores if s.in_b50 and not s.is_b15), key=lambda x: x.official_rating, reverse=True)[:35]
        b15_s = sorted((s for s in scores if s.in_b50 and s.is_b15), key=lambda x: x.official_rating, reverse=True)[:15]
        b35_uids = [s.chart_uid for s in b35_s]
        b15_uids = [s.chart_uid for s in b15_s]
    else:
        smap = {s.chart_uid: s for s in scores}
        b35_s = [smap[u] for u in b35_uids if u in smap]
        b15_s = [smap[u] for u in b15_uids if u in smap]

    b35_r = sum(s.official_rating for s in b35_s)
    b15_r = sum(s.official_rating for s in b15_s)
    return PlayerSnapshot(
        account_key=account_key,
        source="diving_fish",
        display_name=account_key,
        total_rating=b35_r + b15_r,
        b35_rating=b35_r,
        b15_rating=b15_r,
        b35_floor=min((s.official_rating for s in b35_s), default=0),
        b15_floor=min((s.official_rating for s in b15_s), default=0),
        scores=scores,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
        is_full_records=is_full_records,
    )


def _notes_from_ratios(
    total: int,
    *,
    chart_type: str,
    slide_r: float,
    hold_r: float,
    touch_r: float,
    break_r: float,
) -> tuple[int, int, int, int, int]:
    """Build integer `(tap, hold, slide, touch, break)` summing to `total`."""
    t_r = 0.0 if chart_type == "sd" else touch_r
    hold = max(1, int(round(total * hold_r)))
    slide = max(1, int(round(total * slide_r)))
    touch = 0 if chart_type == "sd" else max(1, int(round(total * t_r)))
    brk = max(1, int(round(total * break_r)))
    tap = max(10, total - hold - slide - touch - brk)
    return tap, hold, slide, touch, brk


def _build_realistic_catalog() -> list[CanonicalChart]:
    """Generate a balanced catalog covering <=7.9 Basic/Adv filler plus Lv.8–14+, SD & DX, BPM 120–225.

    Mirroring real maimai DX catalog proportions (no player-skewing duplication):
    160 charts per main bracket + 240 Basic/Adv `<=7.9` charts (880 total) so tests catch
    any leakage of `<=7.9` low-note/high-tap charts into `8.0-10.9` novice calibration.
    """
    catalog: list[CanonicalChart] = []

    bracket_specs = [
        # (name, ds_values, base_total, step_total, avg_acc)
        ("8.0-10.9", [10.1, 10.4, 10.7, 10.9], 360, 45, 98.8),
        ("11.0-12.9", [11.2, 11.7, 12.2, 12.7], 500, 60, 99.0),
        ("13.0-13.9", [13.1, 13.3, 13.5, 13.8], 670, 80, 99.3),
        (">=14.0", [14.0, 14.2, 14.4, 14.6], 890, 85, 99.1),
    ]
    bpm_cycle = [122.0, 132.0, 142.0, 155.0, 168.0, 174.0, 185.0, 198.0, 210.0, 222.0]

    idx = 0
    for brk_name, ds_vals, base_total, step_total, base_avg in bracket_specs:
        # 4 copies × 5 style archetypes × 2 chart types (SD/DX) × 4 ds = 160 charts per bracket.
        for rep in range(4):
            for style_i in range(5):
                for ctype in ("sd", "dx"):
                    for ds_i, ds in enumerate(ds_vals):
                        total = base_total + style_i * step_total + rep * 5
                        if brk_name == "8.0-10.9":
                            slide_base, brk_base = 0.04, 0.025
                        elif brk_name == "11.0-12.9":
                            slide_base, brk_base = 0.06, 0.028
                        elif brk_name == "13.0-13.9":
                            slide_base, brk_base = 0.08, 0.028
                        else:
                            slide_base, brk_base = 0.06, 0.030

                        # Rotate dominant style cleanly across style_i 0..4
                        if style_i == 0:  # high tap
                            slide_r, hold_r, touch_r, break_r = slide_base * 0.7, 0.03, 0.05, brk_base
                            tags = ["键盘谱"]
                        elif style_i == 1:  # high slide
                            slide_r, hold_r, touch_r, break_r = slide_base + 0.12, 0.04, 0.06, brk_base
                            tags = ["星星谱"]
                        elif style_i == 2:  # high hold/touch
                            slide_r = slide_base
                            hold_r = 0.11 if ctype == "sd" else 0.09
                            touch_r = 0.11
                            break_r = brk_base
                            tags = ["交互"]
                        elif style_i == 3:  # high break density (绝赞海)
                            slide_r, hold_r, touch_r, break_r = slide_base, 0.05, 0.07, brk_base + 0.07
                            tags = ["绝赞段"]
                        else:  # high notes / stamina
                            slide_r, hold_r, touch_r, break_r = slide_base + 0.03, 0.05, 0.08, brk_base + 0.02
                            tags = ["高物量"]

                        tap, hold, slide, touch, brk = _notes_from_ratios(
                            total,
                            chart_type=ctype,
                            slide_r=slide_r,
                            hold_r=hold_r,
                            touch_r=touch_r,
                            break_r=break_r,
                        )
                        bpm = bpm_cycle[idx % len(bpm_cycle)]
                        is_new = (idx % 4 == 0)
                        uid = f"cat_{brk_name}_{rep}_{style_i}_{ctype}_{ds_i}:{ctype}:3"
                        catalog.append(
                            _mk_chart(
                                uid,
                                title=f"Cat_{brk_name}_{rep}_{style_i}_{ctype}_{ds_i}",
                                chart_type=ctype,
                                ds=ds,
                                fit_diff=ds,
                                is_new=is_new,
                                bpm=bpm,
                                tap=tap,
                                hold=hold,
                                slide=slide,
                                touch=touch,
                                brk=brk,
                                global_avg=base_avg,
                                std_dev=0.45,
                                cnt=600,
                                sss_rate=0.50,
                                sssp_rate=0.28,
                                tags=tags,
                            )
                        )
                        idx += 1

    # Add 240 Basic/Advanced filler charts (<=7.9) mirroring real CN catalog skew:
    # low total notes (~180–340), high tap ratio (~0.80–0.90), low slide ratio (~0.03–0.06).
    for i in range(240):
        ctype = "dx" if i % 2 == 0 else "sd"
        ds = [3.5, 5.0, 6.2, 7.5][i % 4]
        total = 180 + (i % 9) * 20
        slide_r = 0.03 + (i % 4) * 0.01
        hold_r = 0.05 + (i % 3) * 0.015
        touch_r = 0.04
        break_r = 0.025 + (i % 3) * 0.01
        tap, hold, slide, touch, brk = _notes_from_ratios(
            total,
            chart_type=ctype,
            slide_r=slide_r,
            hold_r=hold_r,
            touch_r=touch_r,
            break_r=break_r,
        )
        catalog.append(
            _mk_chart(
                f"cat_bas_{i}:{ctype}:0",
                title=f"Cat_BAS_{i}",
                chart_type=ctype,
                ds=ds,
                fit_diff=ds,
                is_new=(i % 4 == 0),
                bpm=bpm_cycle[i % len(bpm_cycle)],
                tap=tap,
                hold=hold,
                slide=slide,
                touch=touch,
                brk=brk,
                global_avg=99.0,
                std_dev=0.45,
                cnt=600,
                sss_rate=0.65,
                sssp_rate=0.40,
            )
        )
    return catalog


# ----------------------------------------------------------------------
# T-01: Extreme pure specialist (49x 13+ Slide + 1x 10+ top Tap AP)
# ----------------------------------------------------------------------


def test_t01_pure_slide_specialist_immune_to_low_level_tap_ap() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []
    b35_uids: list[str] = []
    b15_uids: list[str] = []

    for i in range(49):
        is_new = i >= 34
        ctype = "dx" if i % 2 == 0 else "sd"
        tap, hold, slide, touch, brk = _notes_from_ratios(
            720 + (i % 5) * 15,
            chart_type=ctype,
            slide_r=0.21,
            hold_r=0.04,
            touch_r=0.06,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t01_slide_{i}:{ctype}:3",
            title=f"SlideSpec_{i}",
            chart_type=ctype,
            ds=13.6,
            fit_diff=13.5,
            is_new=is_new,
            bpm=165.0 + (i % 3) * 10.0,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.4,
            std_dev=0.45,
            tags=["星星谱"],
        )
        catalog.append(c)
        scores.append(_mk_score(c, 100.35 + (i % 4) * 0.05, is_b15=is_new, in_b50=True))
        (b15_uids if is_new else b35_uids).append(c.chart_uid)

    # 1x 10+ top Tap AP (100.9%) trying to pollute the player profile!
    tap_10 = _mk_chart(
        "t01_tap_10:sd:3",
        title="TapFarm10",
        chart_type="sd",
        ds=10.7,
        fit_diff=10.6,
        is_new=False,
        bpm=170.0,
        tap=380,
        hold=10,
        slide=10,
        touch=0,
        brk=10,
        global_avg=98.5,
        std_dev=0.4,
        tags=["键盘谱"],
    )
    catalog.append(tap_10)
    scores.append(_mk_score(tap_10, 100.90, is_b15=False, in_b50=True))
    b35_uids.append(tap_10.chart_uid)

    # Candidate 13.7 Slide vs Tap (Tap has slightly higher SSS+ rate to verify rerank flips it!).
    c_slide = _mk_chart(
        "t01_cand_slide:dx:3",
        title="CandSlide137",
        chart_type="dx",
        ds=13.7,
        fit_diff=13.5,
        is_new=False,
        bpm=170.0,
        tap=450,
        hold=30,
        slide=170,
        touch=45,
        brk=25,
        sssp_rate=0.35,
        sss_rate=0.65,
        tags=["星星谱"],
    )
    c_tap = _mk_chart(
        "t01_cand_tap:sd:3",
        title="CandTap137",
        chart_type="sd",
        ds=13.7,
        fit_diff=13.5,
        is_new=False,
        bpm=170.0,
        tap=660,
        hold=20,
        slide=20,
        touch=0,
        brk=20,
        sssp_rate=0.40,
        sss_rate=0.70,
        tags=["键盘谱"],
    )
    catalog.extend([c_slide, c_tap])

    snapshot = _build_snapshot(
        "diving_fish:t01",
        scores,
        is_full_records=False,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
    )
    talent_engine = TalentTreeEngine()
    profile = talent_engine.build_profile(snapshot, catalog)
    dim_map = {d.key: d for d in profile.report.dimensions}

    # Level-fit weight crushes the 10+ chart (~0.002).
    w_tap10 = math.exp(-((profile.d_main - 10.7) ** 2) / (2 * LEVEL_FIT_SIGMA ** 2))
    assert w_tap10 < 0.01

    assert len(profile.report.dimensions) == 7
    assert dim_map["slide"].score >= 60.0
    assert dim_map["slide"].bias > 0.1
    assert "星星" in profile.report.strengths

    # Tap must NOT be falsely labeled a strength!
    assert "点击" not in profile.report.strengths
    assert dim_map["tap"].bias <= 0.0
    assert dim_map["tap"].score <= 50.0

    rec_engine = TierRecommenderEngine(talent_engine)
    rec = rec_engine.recommend(
        snapshot,
        catalog,
        profile=profile,
        strategy="custom",
        ds_min=13.7,
        ds_max=13.7,
        pool="b35",
        per_tier_limit=10,
        recall_size=20,
    )
    uids_137 = [r.chart_uid for r in rec.tiers[0].recommendations]
    assert uids_137.index("t01_cand_slide:dx:3") < uids_137.index("t01_cand_tap:sd:3")


# ----------------------------------------------------------------------
# T-02: 14500 Fast Tap specialist
# ----------------------------------------------------------------------


def test_t02_fast_tap_specialist() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []

    for i in range(50):
        is_new = i >= 35
        ds = 13.5 + (i % 6) * 0.1
        is_fast_tap = i < 34
        bpm = 195.0 + (i % 4) * 7.0 if is_fast_tap else 140.0 + (i % 3) * 15.0
        tap, hold, slide, touch, brk = _notes_from_ratios(
            780,
            chart_type="dx",
            slide_r=0.05 if is_fast_tap else 0.14,
            hold_r=0.04,
            touch_r=0.06,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t02_{i}:dx:3",
            ds=ds,
            is_new=is_new,
            bpm=bpm,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.3,
            std_dev=0.45,
        )
        catalog.append(c)
        acc = 100.45 if is_fast_tap else 99.35
        scores.append(_mk_score(c, acc, is_b15=is_new, in_b50=True))

    snapshot = _build_snapshot("diving_fish:t02", scores, is_full_records=False)
    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, catalog)
    dim_map = {d.key: d for d in profile.report.dimensions}

    assert "点击" in profile.report.strengths
    assert "高速爆发" in profile.report.strengths
    assert dim_map["tap"].score >= 60.0
    assert dim_map["bpm_fast"].score >= 60.0
    assert dim_map["bpm_fast"].score > dim_map["bpm_slow_mid"].score + 10.0

    cand_195_tap = _mk_chart(
        "t02_cand:dx:3",
        ds=13.8,
        fit_diff=13.8,
        bpm=195.0,
        tap=660,
        hold=30,
        slide=40,
        touch=30,
        brk=20,
    )
    pdiff = engine.personal_diff(cand_195_tap, profile)
    assert pdiff.personal_diff < pdiff.base_diff
    assert pdiff.bias_user > 0.08


# ----------------------------------------------------------------------
# T-03: 13800 Slow/Mid + SD Hold specialist + 1 bad 195 BPM score
# ----------------------------------------------------------------------


def test_t03_slow_mid_sd_hold_specialist_not_corrupted_by_one_fast_score() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []

    # 39 SD Hold + Slow/Mid (125–155 BPM) strong charts + 10 neutral mid charts + 1 bad 195 BPM
    for i in range(49):
        is_new = i >= 34
        ctype = "sd" if not is_new else "dx"
        is_spec = i < 36
        bpm = 125.0 + (i % 7) * 5.0 if is_spec else 168.0
        tap, hold, slide, touch, brk = _notes_from_ratios(
            700,
            chart_type=ctype,
            slide_r=0.07,
            hold_r=0.12 if is_spec else 0.04,
            touch_r=0.10 if is_spec else 0.04,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t03_{i}:{ctype}:3",
            chart_type=ctype,
            ds=13.0 if is_new else 13.1,
            is_new=is_new,
            bpm=bpm,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.2,
            std_dev=0.45,
        )
        catalog.append(c)
        acc = 100.35 if is_spec else 99.10
        scores.append(_mk_score(c, acc, is_b15=is_new, in_b50=True))

    # 1 bad 195 BPM score (w_H high, w_L+w_M < 0.2 -> must NOT touch bpm_slow_mid!)
    bad_fast = _mk_chart(
        "t03_bad_fast:dx:3",
        chart_type="dx",
        ds=13.2,
        is_new=False,
        bpm=195.0,
        tap=520,
        hold=30,
        slide=80,
        touch=40,
        brk=30,
        global_avg=99.4,
        std_dev=0.45,
    )
    catalog.append(bad_fast)
    scores.append(_mk_score(bad_fast, 97.8, is_b15=False, in_b50=True))

    snapshot = _build_snapshot("diving_fish:t03", scores, is_full_records=False)
    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, catalog)
    dim_map = {d.key: d for d in profile.report.dimensions}

    # SD hold charts must NOT be dropped despite zero Touch notes!
    assert dim_map["hold_touch"].sample_count >= 30
    assert dim_map["hold_touch"].score >= 60.0
    assert "长条触控" in profile.report.strengths

    # Slow/Mid BPM preserved and exact sample count excludes the 195 BPM chart (49, not 50).
    assert dim_map["bpm_slow_mid"].sample_count == 49
    assert dim_map["bpm_slow_mid"].score >= 58.0
    assert "低中速控准" in profile.report.strengths
    assert dim_map["bpm_fast"].sample_count == 1


# ----------------------------------------------------------------------
# T-04: 15500+ high-acc player (no 7-axis 90+ collapse)
# ----------------------------------------------------------------------


def test_t04_high_rating_player_centered_no_90_plus_collapse() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []

    # Balanced styles across all 50 charts in 13.9–14.5; ALL above global_avg (100.4%–100.9%).
    for i in range(50):
        is_new = i >= 35
        style = i % 5
        ds = 14.0 + (i % 6) * 0.1
        bpm = [130.0, 150.0, 170.0, 190.0, 210.0][style]
        ctype = "dx" if i % 2 == 0 else "sd"
        if style == 0:  # tap
            notes = _notes_from_ratios(920, chart_type=ctype, slide_r=0.04, hold_r=0.03, touch_r=0.05, break_r=0.025)
            acc = 100.52
        elif style == 1:  # slide (relative weakest, still > global avg!)
            notes = _notes_from_ratios(920, chart_type=ctype, slide_r=0.17, hold_r=0.03, touch_r=0.05, break_r=0.025)
            acc = 100.05
        elif style == 2:  # hold_touch
            notes = _notes_from_ratios(920, chart_type=ctype, slide_r=0.06, hold_r=0.11, touch_r=0.11, break_r=0.025)
            acc = 100.45
        elif style == 3:  # high break density (绝赞海 - strong!)
            notes = _notes_from_ratios(920, chart_type=ctype, slide_r=0.06, hold_r=0.04, touch_r=0.06, break_r=0.11)
            acc = 100.92
        else:  # high notes stamina (strong!)
            notes = _notes_from_ratios(1220, chart_type=ctype, slide_r=0.06, hold_r=0.04, touch_r=0.06, break_r=0.03)
            acc = 100.90
        tap, hold, slide, touch, brk = notes
        c = _mk_chart(
            f"t04_{i}:{ctype}:3",
            chart_type=ctype,
            ds=ds,
            is_new=is_new,
            bpm=bpm,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.6,
            std_dev=0.40,
        )
        catalog.append(c)
        scores.append(_mk_score(c, acc, is_b15=is_new, in_b50=True))

    snapshot = _build_snapshot("diving_fish:t04", scores, is_full_records=True)
    assert snapshot.total_rating >= 15500

    profile = TalentTreeEngine().build_profile(snapshot, catalog)
    dim_map = {d.key: d for d in profile.report.dimensions}

    # Centering prevents 7-axis 90+ collapse.
    assert max(d.score for d in profile.report.dimensions) < 90.0
    assert not all(d.score >= 70.0 for d in profile.report.dimensions)

    # Notes & Break are relative strengths; Slide is relative weaker.
    assert dim_map["notes"].score >= 58.0
    assert dim_map["break"].score >= 58.0
    assert "耐力物量" in profile.report.strengths
    assert "绝赞密度" in profile.report.strengths
    assert dim_map["slide"].score < 45.0
    assert dim_map["slide"].score < dim_map["notes"].score - 15.0
    assert dim_map["slide"].score < dim_map["break"].score - 15.0


# ----------------------------------------------------------------------
# T-05: 10500 novice Lv.10–11 (no 20- collapse, Notes active at ~520, 170 BPM -> slow_mid)
# ----------------------------------------------------------------------


def test_t05_novice_10500_no_collapse_notes_active_and_step_ladder() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []

    for i in range(50):
        is_new = i >= 35
        is_spec = i < 35
        ds = 10.2 + (i % 5) * 0.15 if is_spec else (10.7 + (i % 3) * 0.1 if i < 45 else 11.0 + (i % 2) * 0.1)
        bpm = 170.0 if is_spec else 208.0
        total = 525 if is_spec else 360
        tap, hold, slide, touch, brk = _notes_from_ratios(
            total,
            chart_type="dx",
            slide_r=0.05,
            hold_r=0.05,
            touch_r=0.06,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t05_{i}:dx:3",
            ds=ds,
            is_new=is_new,
            bpm=bpm,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=98.8,
            std_dev=0.5,
        )
        catalog.append(c)
        # Every score below global_avg (typical novice) yet better on spec charts.
        acc = 98.1 if is_spec else 97.1
        scores.append(_mk_score(c, acc, is_b15=is_new, in_b50=True))

    snapshot = _build_snapshot("diving_fish:t05", scores, is_full_records=False)
    assert 9800 <= snapshot.total_rating <= 11200

    talent_engine = TalentTreeEngine()
    profile = talent_engine.build_profile(snapshot, catalog)
    dim_map = {d.key: d for d in profile.report.dimensions}

    # No 7-axis 20- collapse despite all scores sitting below global_avg.
    assert min(d.score for d in profile.report.dimensions) > 20.0
    assert not all(d.score <= 40.0 for d in profile.report.dimensions)

    # Conditional Lv.10 bracket quantiles activate Notes around ~520 notes!
    assert dim_map["notes"].sample_count >= 30
    assert dim_map["notes"].score >= 58.0
    assert "耐力物量" in profile.report.strengths

    # 170 BPM drives bpm_slow_mid, not bpm_fast.
    assert dim_map["bpm_slow_mid"].sample_count >= 35
    assert dim_map["bpm_slow_mid"].score > dim_map["bpm_fast"].score

    # Step ladder for 10500 -> 15000 decomposes and targets ~10.5–11.5.
    rec_engine = TierRecommenderEngine(talent_engine)
    goal, stage, notice, ds_low, ds_high = rec_engine.compute_step_ladder(
        current_rating=10500,
        floor_rating=195,
        d_top15=profile.report.top15_avg_ds,
        target_rating=15000,
        aggression="balanced",
    )
    assert goal == 15000
    assert stage < 15000 and notice is not None
    assert 10.2 <= ds_low <= 10.9
    assert 11.1 <= ds_high <= 11.7


# ----------------------------------------------------------------------
# T-06: Balanced generalist (all 7 axes in 45–55, abs(bias_user) < 0.08)
# ----------------------------------------------------------------------


def test_t06_balanced_generalist_stays_neutral() -> None:
    catalog = _build_realistic_catalog()
    # Select 35 B35 + 15 B15 charts directly from the balanced 13.0-13.9 catalog slice.
    all_13 = [c for c in catalog if ds_bracket(c.ds) == "13.0-13.9"]
    chosen_b35 = [c for c in all_13 if not c.is_new][:35]
    chosen_b15 = [c for c in all_13 if c.is_new][:15]
    assert len(chosen_b35) == 35 and len(chosen_b15) == 15

    # Ensure balanced exact style counts (7 per style in B35, 3 per style in B15) using catalog indices.
    def _pick_balanced(pool_charts: list[CanonicalChart], per_style: int) -> list[CanonicalChart]:
        picked: list[CanonicalChart] = []
        for s_i in range(5):
            matching = [c for c in pool_charts if f"_{s_i}_" in c.chart_uid]
            picked.extend(matching[:per_style])
        return picked

    chosen_b35 = _pick_balanced([c for c in all_13 if not c.is_new], 7)
    chosen_b15 = _pick_balanced([c for c in all_13 if c.is_new], 3)
    assert len(chosen_b35) == 35 and len(chosen_b15) == 15
    full_catalog = catalog

    scores = [_mk_score(c, c.global_avg + 0.15, is_b15=False, in_b50=True) for c in chosen_b35]
    scores += [_mk_score(c, c.global_avg + 0.15, is_b15=True, in_b50=True) for c in chosen_b15]
    snapshot = _build_snapshot(
        "diving_fish:t06",
        scores,
        is_full_records=False,
        b35_uids=[c.chart_uid for c in chosen_b35],
        b15_uids=[c.chart_uid for c in chosen_b15],
    )

    engine = TalentTreeEngine()
    profile = engine.build_profile(snapshot, full_catalog)

    for dim in profile.report.dimensions:
        assert 45.0 <= dim.score <= 55.0, f"{dim.key} drifted out of neutral: {dim.score}"
    assert profile.report.strengths == []
    assert profile.report.weaknesses == []

    # Check bias_user across diverse candidate charts stays < 0.08.
    for cand in all_13[:10]:
        pdiff = engine.personal_diff(cand, profile)
        assert abs(pdiff.bias_user) < 0.08, f"{cand.chart_uid} bias_user={pdiff.bias_user}"
        assert abs(pdiff.personal_diff - pdiff.base_diff) < 0.08


# ----------------------------------------------------------------------
# T-07: B15 floor lagging & 7 empty slots
# ----------------------------------------------------------------------


def test_t07_b15_lagging_and_7_empty_slots_no_floor_downgrade() -> None:
    catalog = _build_realistic_catalog()
    scores: list[CanonicalScore] = []
    b35_uids: list[str] = []
    b15_uids: list[str] = []

    # 35 full B35 charts with floor 292 (ds=13.0 @ 100.5% -> 292)
    for i in range(35):
        c = _mk_chart(
            f"t07_b35_{i}:dx:3",
            ds=13.0 if i == 34 else 13.4,
            is_new=False,
            bpm=170.0,
            tap=500,
            hold=60,
            slide=80,
            touch=40,
            brk=25,
        )
        catalog.append(c)
        acc = 100.50 if i == 34 else 100.50
        scores.append(_mk_score(c, acc, is_b15=False, in_b50=True))
        b35_uids.append(c.chart_uid)

    # 8 B15 charts with floor 278 (7 empty slots! ds=13.2 @ 99.5% -> 277; let's use exact 278!)
    for i in range(8):
        c = _mk_chart(
            f"t07_b15_{i}:dx:3",
            ds=12.9 if i == 7 else 13.2,
            is_new=True,
            bpm=170.0,
            tap=500,
            hold=60,
            slide=80,
            touch=40,
            brk=25,
        )
        catalog.append(c)
        # Force floor exactly 278 on the lowest B15 score.
        s = _mk_score(c, 100.00 if i == 7 else 100.30, is_b15=True, in_b50=True)
        if i == 7:
            s = s.model_copy(update={"official_rating": 278})
        scores.append(s)
        b15_uids.append(c.chart_uid)

    # Plenty of B35 and B15 candidates at 13.5 so volume bias would normally crush B15.
    for i in range(25):
        catalog.append(
            _mk_chart(
                f"t07_cand_b35_{i}:dx:3",
                ds=13.5,
                is_new=False,
                bpm=170.0,
                tap=500,
                hold=60,
                slide=80,
                touch=40,
                brk=25,
                sssp_rate=0.90,
            )
        )
    for i in range(5):
        catalog.append(
            _mk_chart(
                f"t07_cand_b15_{i}:dx:3",
                ds=13.5,
                is_new=True,
                bpm=170.0,
                tap=500,
                hold=60,
                slide=80,
                touch=40,
                brk=25,
                sssp_rate=0.45,
            )
        )

    snapshot = _build_snapshot(
        "diving_fish:t07",
        scores,
        is_full_records=False,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
    )
    assert snapshot.b35_floor == 292
    assert snapshot.b15_floor == 278

    rec_engine = TierRecommenderEngine()
    report = rec_engine.recommend(
        snapshot,
        catalog,
        strategy="auto",
        target_rating=15000,
        pool="auto",
        per_tier_limit=5,
    )

    assert report.effective_pool == "b15"
    assert report.b35_floor == 292
    assert report.b15_floor == 278  # NEVER downgraded to 0!
    assert report.b35_count == 35
    assert report.b15_count == 8
    assert report.b35_empty_slots == 0
    assert report.b15_empty_slots == 7
    assert report.slot_fill_notice is not None
    assert "7 空槽" in report.slot_fill_notice
    assert str(7 * 278) in report.slot_fill_notice

    # Floor anchor stays >= 12.x (never drops to Lv.1 water charts).
    assert report.ds_min >= 12.0
    assert report.total_recommendations > 0
    assert all(rec.pool == "b15" for t in report.tiers for rec in t.recommendations)

    md = format_tier_report_markdown(report)
    assert "auto→B15" in md
    assert "7 空槽" in md
    assert "1946" in md


# ----------------------------------------------------------------------
# T-08: B50-only vs Full-Records comparison
# ----------------------------------------------------------------------


def test_t08_b50_only_vs_full_records_traction_and_patch_discovery() -> None:
    catalog = _build_realistic_catalog()
    b50_scores: list[CanonicalScore] = []
    b35_uids: list[str] = []
    b15_uids: list[str] = []

    # 50 strong Slide + Fast BPM charts forming B50.
    for i in range(50):
        is_new = i >= 35
        tap, hold, slide, touch, brk = _notes_from_ratios(
            740,
            chart_type="dx",
            slide_r=0.20,
            hold_r=0.04,
            touch_r=0.06,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t08_b50_{i}:dx:3",
            ds=13.5,
            is_new=is_new,
            bpm=204.0,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.3,
            std_dev=0.45,
        )
        catalog.append(c)
        b50_scores.append(_mk_score(c, 100.35, is_b15=is_new, in_b50=True))
        (b15_uids if is_new else b35_uids).append(c.chart_uid)

    # 100 low-score Tap + Slow history charts (ONLY present in full-records mode!).
    history_scores: list[CanonicalScore] = []
    for i in range(100):
        tap, hold, slide, touch, brk = _notes_from_ratios(
            760,
            chart_type="sd",
            slide_r=0.04,
            hold_r=0.04,
            touch_r=0.0,
            break_r=0.03,
        )
        c = _mk_chart(
            f"t08_hist_{i}:sd:3",
            chart_type="sd",
            ds=13.4,
            is_new=False,
            bpm=130.0,
            tap=tap,
            hold=hold,
            slide=slide,
            touch=touch,
            brk=brk,
            global_avg=99.4,
            std_dev=0.45,
        )
        catalog.append(c)
        history_scores.append(_mk_score(c, 98.2, is_b15=False, in_b50=False))

    # 1 patchable 99.3% chart outside B50 (ds=13.7 -> SSS+ yields large net gain).
    patch_chart = _mk_chart(
        "t08_patch:dx:3",
        title="PatchTarget137",
        ds=13.7,
        fit_diff=13.5,
        is_new=False,
        bpm=200.0,
        tap=450,
        hold=30,
        slide=170,
        touch=45,
        brk=25,
        global_avg=99.4,
    )
    catalog.append(patch_chart)
    patch_score = _mk_score(patch_chart, 99.3, is_b15=False, in_b50=False)

    # Friendly unplayed Tap chart to compare B50-only attenuation vs Full-Records penalty.
    weak_style_chart = _mk_chart(
        "t08_weak_cand:sd:3",
        title="FriendlyTap137",
        chart_type="sd",
        ds=13.7,
        fit_diff=13.4,
        is_new=False,
        bpm=132.0,
        tap=660,
        hold=25,
        slide=20,
        touch=0,
        brk=25,
    )
    catalog.append(weak_style_chart)

    snap_b50 = _build_snapshot(
        "diving_fish:t08",
        b50_scores,
        is_full_records=False,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
    )
    snap_full = _build_snapshot(
        "diving_fish:t08",
        b50_scores + history_scores + [patch_score],
        is_full_records=True,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
    )

    talent_engine = TalentTreeEngine()
    prof_b50 = talent_engine.build_profile(snap_b50, catalog)
    prof_full = talent_engine.build_profile(snap_full, catalog)

    # B50-only mode emits transparent positive-traction note.
    assert any("B50-only" in note for note in prof_b50.report.notes)
    assert not any("B50-only" in note for note in prof_full.report.notes)

    # B50-only preserves positive strength bias on Slide/Fast BPM.
    dim_b50 = {d.key: d for d in prof_b50.report.dimensions}
    assert dim_b50["slide"].bias > 0.1
    assert dim_b50["bpm_fast"].bias > 0.1

    # B50-only attenuates negative penalty vs Full-Records full two-sided weakness detection.
    pdiff_b50 = talent_engine.personal_diff(weak_style_chart, prof_b50)
    pdiff_full = talent_engine.personal_diff(weak_style_chart, prof_full)
    assert pdiff_full.bias_user < pdiff_b50.bias_user < 0.0
    assert pdiff_b50.personal_diff < pdiff_full.personal_diff

    assert "点击" in prof_full.report.weaknesses
    assert "低中速控准" in prof_full.report.weaknesses

    # Full-Records discovers the 99.3% patchable chart outside B50; B50-only does not have it.
    rec_engine = TierRecommenderEngine(talent_engine)
    patch_full = rec_engine.recommend(
        snap_full, catalog, profile=prof_full, strategy="custom", ds_min=13.7, ds_max=13.7, pool="b35", focus="patch"
    )
    patch_b50 = rec_engine.recommend(
        snap_b50, catalog, profile=prof_b50, strategy="custom", ds_min=13.7, ds_max=13.7, pool="b35", focus="patch"
    )
    full_uids = [r.chart_uid for t in patch_full.tiers for r in t.recommendations]
    b50_uids = [r.chart_uid for t in patch_b50.tiers for r in t.recommendations]
    assert full_uids == ["t08_patch:dx:3"]
    assert patch_full.tiers[0].recommendations[0].is_patch is True
    assert b50_uids == []


def test_balanced_lv10_novice_not_skewed_by_basic_adv_charts() -> None:
    """Balanced Lv.10–10.9 novice stays neutral despite 240 low-note `<=7.9` filler charts."""
    catalog = _build_realistic_catalog()
    lv10_charts = [c for c in catalog if ds_bracket(c.ds) == "8.0-10.9"]
    b35_pool = [c for c in lv10_charts if not c.is_new]
    b15_pool = [c for c in lv10_charts if c.is_new]

    def _pick_balanced(pool_charts: list[CanonicalChart], per_style: int) -> list[CanonicalChart]:
        picked: list[CanonicalChart] = []
        for s_i in range(5):
            matching = [c for c in pool_charts if f"_{s_i}_" in c.chart_uid]
            picked.extend(matching[:per_style])
        return picked

    chosen_b35 = _pick_balanced(b35_pool, 7)
    chosen_b15 = _pick_balanced(b15_pool, 3)
    assert len(chosen_b35) == 35 and len(chosen_b15) == 15

    scores = [_mk_score(c, c.global_avg - 0.5, is_b15=False, in_b50=True) for c in chosen_b35]
    scores += [_mk_score(c, c.global_avg - 0.5, is_b15=True, in_b50=True) for c in chosen_b15]
    snapshot = _build_snapshot(
        "diving_fish:lv10_balanced",
        scores,
        is_full_records=False,
        b35_uids=[c.chart_uid for c in chosen_b35],
        b15_uids=[c.chart_uid for c in chosen_b15],
    )

    profile = TalentTreeEngine().build_profile(snapshot, catalog)
    for dim in profile.report.dimensions:
        assert 45.0 <= dim.score <= 55.0, f"{dim.key} skewed by <=7.9 charts: {dim.score}"
    assert profile.report.strengths == []
    assert profile.report.weaknesses == []
