"""Unit tests for the circle-theme SVG design system and 4 poster builders."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

import pytest
import resvg_py

from maimai_recommender_mcp.schema import (
    CanonicalChart,
    ChartFitReport,
    ChartNotes,
    DsTierGroup,
    PeerB50Entry,
    PeerB50Report,
    PlayerSnapshot,
    RatingGainTarget,
    TalentDimension,
    TalentTreeReport,
    TierChartRecommendation,
    TierRecommendationReport,
)
from maimai_recommender_mcp.viz.cards import (
    build_chart_fit_card_svg,
    build_peer_b50_card_svg,
    build_talent_card_svg,
    build_tier_card_svg,
)
from maimai_recommender_mcp.viz.components import (
    render_diverging_tag_bars,
    truncate_visual,
    visual_units,
    wrap_visual_lines,
)
from maimai_recommender_mcp.viz.radar import render_radar_svg_fragment
from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    achievement_to_rank,
    difficulty_style,
    rating_tier_style,
)

SVG_NS = {"svg": "http://www.w3.org/2000/svg"}

# Minimal valid 1x1 sky-blue PNG data URI for testing embedded jacket images.
_TINY_PNG_URI = "data:image/png;base64," + base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
        "0000000c4944415408d763a8e6fc0f00040c01f079b73d7c0000000049454e44ae426082"
    )
).decode("ascii")


def _parse_svg(svg: str, expected_w: int, expected_h: int) -> ET.Element:
    assert svg.startswith("<svg ")
    assert svg.endswith("</svg>")
    assert "<foreignObject" not in svg
    assert "rgba(" not in svg
    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.attrib["width"] == str(expected_w)
    assert root.attrib["height"] == str(expected_h)
    assert root.attrib["viewBox"] == f"0 0 {expected_w} {expected_h}"
    return root


def _rasterize_png(svg: str) -> bytes:
    png = resvg_py.svg_to_bytes(svg_string=svg)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 1000
    return png


def _sample_talent_report(**overrides: object) -> TalentTreeReport:
    base = dict(
        account_key="CirclePlayer",
        total_rating=15120,
        b35_rating=10620,
        b15_rating=4500,
        b35_floor=300,
        b15_floor=295,
        b35_count=35,
        b15_count=15,
        b35_empty_slots=0,
        b15_empty_slots=0,
        b35_median=302.0,
        b15_median=298.5,
        top15_avg_ds=14.12,
        avg_fit_diff=13.88,
        sample_scores_count=50,
        dimensions=[
            TalentDimension(key="tap", label="点击底力 (Tap)", score=76.0, bias=0.22, sample_count=30),
            TalentDimension(key="slide", label="星星滑键 (Slide)", score=84.0, bias=0.31, sample_count=25),
            TalentDimension(key="hold_touch", label="长条触控 (Hold/Touch)", score=55.0, bias=0.04, sample_count=18),
            TalentDimension(key="break", label="绝赞密度 (Break)", score=42.0, bias=-0.15, sample_count=22),
            TalentDimension(key="notes", label="耐力物量 (Notes)", score=47.0, bias=-0.06, sample_count=27),
            TalentDimension(key="bpm_fast", label="高速爆发 (Fast BPM)", score=69.0, bias=0.18, sample_count=24),
            TalentDimension(key="bpm_slow_mid", label="低中速控准 (Slow/Mid BPM)", score=38.0, bias=-0.20, sample_count=19),
        ],
        tag_biases={
            "星星谱": 0.28,
            "交互": 0.16,
            "体力谱": -0.24,
            "高物量": -0.18,
            "绝赞段": -0.09,
        },
        tag_samples={"星星谱": 14, "交互": 11, "体力谱": 9, "高物量": 12, "绝赞段": 8},
        strengths=["星星滑键", "点击底力", "高速爆发"],
        weaknesses=["低中速控准", "绝赞密度"],
    )
    base.update(overrides)
    return TalentTreeReport(**base)


def _sample_tier_report(**overrides: object) -> TierRecommendationReport:
    recs = [
        TierChartRecommendation(
            chart_uid=f"song_{i}:dx:{i % 5}",
            title='<A&"B"> 曲0' if i == 0 else f"ホラフキパペット #{i}",
            chart_type="dx" if i % 2 == 0 else "sd",
            level_index=i % 5,
            is_new=(i % 3 == 0),
            pool="b15" if i % 3 == 0 else "b35",
            ds=13.8,
            fit_diff=13.52,
            personal_diff=13.28,
            inflate_bonus=0.28,
            personal_bias=0.24,
            personal_dividend=0.52,
            current_achievement=99.64 if i == 1 else None,
            current_rating=290 if i == 1 else None,
            is_patch=(i == 1),
            cnt=4200,
            sssp_rate=0.38,
            peer_freq=0.72 if i == 2 else None,
            matched_strengths=["星星滑键"] if i % 2 == 0 else [],
            target_gains=[
                RatingGainTarget(label="SS+", achievement=99.5, rating=296, gain=6),
                RatingGainTarget(label="SSS", achievement=100.0, rating=298, gain=11),
                RatingGainTarget(label="SSS+", achievement=100.5, rating=310, gain=23),
            ],
        )
        for i in range(6)
    ]
    base = dict(
        account_key="CirclePlayer",
        strategy="auto",
        focus="all",
        aggression="balanced",
        current_rating=14346,
        goal_rating=15000,
        stage_target_rating=14660,
        stage_notice="目标 15000 分差 654，先拆解至阶段目标 14660 分",
        b35_floor=285,
        b15_floor=280,
        b35_count=35,
        b15_count=14,
        b35_empty_slots=0,
        b15_empty_slots=1,
        ds_min=13.6,
        ds_max=13.9,
        pool="auto",
        effective_pool="all",
        slot_fill_notice="B15 存在 1 个空槽，优先推荐新曲填入",
        tiers=[
            DsTierGroup(ds=13.7, role="safe", role_label="稳妥吃分档", candidate_pool_size=22, recommendations=recs[:3]),
            DsTierGroup(ds=13.8, role="core", role_label="主力涨分档", candidate_pool_size=15, recommendations=recs),
            DsTierGroup(ds=13.9, role="stretch", role_label="小越级冲刺档", candidate_pool_size=9, recommendations=recs[:2]),
        ],
        total_recommendations=11,
    )
    base.update(overrides)
    return TierRecommendationReport(**base)


def _sample_peer_report(**overrides: object) -> PeerB50Report:
    def _entry(idx: int, pool: str, status: str) -> PeerB50Entry:
        return PeerB50Entry(
            chart_uid=f"{pool}_{idx}:dx:{(idx + 2) % 5}",
            title=f'ネコ日和。{idx} <"&">',
            chart_type="dx" if idx % 2 == 0 else "sd",
            level_index=(idx + 2) % 5,
            pool=pool,  # type: ignore[arg-type]
            ds=13.7 + (idx % 3) * 0.1,
            fit_diff=13.55,
            freq=0.74 - idx * 0.05,
            source_layer="L2" if pool == "b35" else "L3",
            sample_count=48,
            median_acc=100.28,
            sssp_rate=0.41,
            user_status=status,  # type: ignore[arg-type]
            user_achievement=100.52 if status == "in_b50" else (99.42 if status == "played_patchable" else None),
            user_rating=306 if status == "in_b50" else None,
            target_gains=[
                RatingGainTarget(label="SSS", achievement=100.0, rating=296, gain=11),
                RatingGainTarget(label="SSS+", achievement=100.5, rating=308, gain=23),
            ],
        )

    base = dict(
        account_key="CirclePlayer",
        target_bucket="14000–14500",
        source_layers_used=["L2", "L3"],
        peer_group_count=12,
        snapshot_sample_size=64,
        b35_entries=[
            _entry(0, "b35", "in_b50"),
            _entry(1, "b35", "played_patchable"),
            _entry(2, "b35", "unplayed"),
            _entry(3, "b35", "played_low"),
            _entry(4, "b35", "unplayed"),
            _entry(5, "b35", "unplayed"),
        ],
        b15_entries=[
            _entry(0, "b15", "in_b50"),
            _entry(1, "b15", "played_patchable"),
            _entry(2, "b15", "unplayed"),
        ],
        notes=["优先清理未玩高频新曲填补 B15 空槽"],
    )
    base.update(overrides)
    return PeerB50Report(**base)


def _sample_chart_fit_report(**overrides: object) -> ChartFitReport:
    chart = CanonicalChart(
        chart_uid="song_fit:dx:4",
        title='桜 & 鼓動 <"Re:MASTER">',
        chart_type="dx",
        level_index=4,
        ds=14.1,
        fit_diff=13.78,
        is_new=True,
        bpm=188.0,
        notes=ChartNotes(tap=620, hold=84, slide=112, touch=98, **{"break": 42}),
        cnt=6521,
        artist="Test Artist <A&B>",
        version="FESTiVAL PLUS",
    )
    base = dict(
        chart=chart,
        pool="b15",
        ds=14.1,
        fit_diff=13.78,
        personal_diff=13.56,
        inflate_bonus=0.32,
        personal_bias=0.22,
        personal_dividend=0.54,
        current_achievement=99.62,
        current_rating=298,
        floor_rating=290,
        in_b50=True,
        dimension_impacts={"slide": 0.14, "tap": 0.09, "break": -0.06},
        tag_impacts={"星星谱": 0.18, "体力谱": -0.07},
        target_gains=[
            RatingGainTarget(label="SS+", achievement=99.5, rating=297, gain=0),
            RatingGainTarget(label="SSS", achievement=100.0, rating=304, gain=6),
            RatingGainTarget(label="SSS+", achievement=100.5, rating=317, gain=19),
        ],
        verdict="强烈推荐冲刺 SSS+：大众定数虚高 +0.32 且精准命中星星滑键强项，个人总红利 +0.54。",
    )
    base.update(overrides)
    return ChartFitReport(**base)


def test_rating_tier_palette_and_official_difficulties() -> None:
    tiers = [
        (0, "blue"),
        (1999, "blue"),
        (2000, "green"),
        (4000, "orange"),
        (7000, "red"),
        (10000, "purple"),
        (12000, "bronze"),
        (13000, "silver"),
        (14000, "gold"),
        (14500, "platinum"),
        (15000, "rainbow"),
        (16500, "rainbow"),
    ]
    for rating, expected_key in tiers:
        style = rating_tier_style(rating)
        assert style.key == expected_key
        assert len(style.stops) >= 3
    assert rating_tier_style(15500).is_rainbow is True
    assert len(rating_tier_style(15500).stops) >= 5

    assert difficulty_style(0, CIRCLE_THEME).accent == "#22bb5b"
    assert difficulty_style(1, CIRCLE_THEME).accent == "#f59e0b"
    assert difficulty_style(2, CIRCLE_THEME).accent == "#f43f5e"
    assert difficulty_style(3, CIRCLE_THEME).accent == "#9333ea"
    rem = difficulty_style(4, CIRCLE_THEME)
    assert rem.is_remaster is True
    assert rem.bg == "#e9d5ff"
    assert rem.border == "#7e22ce"
    assert achievement_to_rank(100.5) == "SSS+"
    assert achievement_to_rank(99.5) == "SS+"


def test_talent_card_top_pinned_b50_notice_and_resvg() -> None:
    report = _sample_talent_report()
    reps = [
        {
            "chart_uid": "rep_1:dx:3",
            "title": "系ぎて",
            "chart_type": "dx",
            "level_index": 3,
            "pool": "b15",
            "ds": 14.0,
            "fit_diff": 13.8,
            "achievement": 100.62,
            "rating": 315,
        },
        {
            "chart_uid": "rep_2:sd:4",
            "title": "絆 <A&B>",
            "chart_type": "sd",
            "level_index": 4,
            "pool": "b35",
            "ds": 13.9,
            "achievement": 100.41,
            "rating": 302,
        },
    ]
    svg, w, h = build_talent_card_svg(
        report,
        is_full_records=False,
        representative_charts=reps,
        covers={"rep_1:dx:3": _TINY_PNG_URI},
    )
    assert (w, h) == (1440, 920)
    root = _parse_svg(svg, w, h)
    assert "RAINBOW" in svg
    assert "B50 优势牵引" in svg
    assert "B35 中位单曲分" in svg and "302" in svg
    assert "B15 中位单曲分" in svg and "298.5" in svg
    assert "中位定数" not in svg
    assert "系ぎて" in svg
    assert "&lt;A&amp;B&gt;" in svg
    assert _TINY_PNG_URI in svg

    # Verify F-07 B50-only notice appears near the top (y < 220).
    notice_texts = [
        el
        for el in root.findall(".//svg:text", SVG_NS)
        if el.text and "仅基于公开 B50" in el.text
    ]
    assert len(notice_texts) == 1
    assert float(notice_texts[0].attrib["y"]) < 220.0

    # Verify full-records mode omits the B50-only limitation warning.
    svg_full, _, _ = build_talent_card_svg(report, is_full_records=True)
    _parse_svg(svg_full, w, h)
    assert "仅基于公开 B50" not in svg_full
    assert "全量成绩诊断" in svg_full

    _rasterize_png(svg)


def test_tier_card_escaping_covers_and_resvg() -> None:
    report = _sample_tier_report()
    svg, w, h = build_tier_card_svg(
        report,
        covers={"song_0:dx:0": _TINY_PNG_URI},
        max_tiers=5,
    )
    assert w == 1600
    assert h > 500
    _parse_svg(svg, w, h)
    assert "&lt;A&amp;&quot;B&quot;&gt;" in svg
    assert "13.8 档" in svg
    assert "阶段拆解上分里程碑" in svg
    assert "SSS+" in svg
    assert _TINY_PNG_URI in svg
    _rasterize_png(svg)


def test_peer_b50_card_states_escaping_and_resvg() -> None:
    report = _sample_peer_report()
    snap = PlayerSnapshot(
        account_key="CirclePlayer",
        source="diving_fish",
        display_name='Player <"DX">',
        total_rating=14420,
        b35_rating=10120,
        b15_rating=4300,
        b35_floor=286,
        b15_floor=281,
        b35_uids=[f"u{i}" for i in range(35)],
        b15_uids=[f"n{i}" for i in range(13)],
    )
    svg, w, h = build_peer_b50_card_svg(
        report,
        snapshot=snap,
        covers={"b35_2:dx:4": _TINY_PNG_URI},
    )
    assert w == 1600
    assert h > 600
    _parse_svg(svg, w, h)
    assert "14000–14500" in svg
    assert "B35 旧曲高频作业" in svg
    assert "B15 新曲高频作业" in svg
    assert "已入B50" in svg
    assert "可补分" in svg
    assert "必抄" in svg
    assert "GOLD" in svg
    assert "&lt;&quot;DX&quot;&gt;" in svg
    assert "&lt;&quot;&amp;&quot;&gt;" in svg
    _rasterize_png(svg)


def test_chart_fit_card_escaping_cover_and_resvg() -> None:
    report = _sample_chart_fit_report()
    svg, w, h = build_chart_fit_card_svg(report, cover_href=_TINY_PNG_URI)
    assert (w, h) == (1120, 480)
    _parse_svg(svg, w, h)
    assert "三维定数对比尺" in svg
    assert "Re:MASTER" in svg
    assert "&lt;&quot;Re:MASTER&quot;&gt;" in svg
    assert "星星谱" in svg
    assert "IN B50" in svg
    assert _TINY_PNG_URI in svg
    _rasterize_png(svg)


def test_empty_states_and_missing_covers_render_cleanly() -> None:
    empty_talent = TalentTreeReport(account_key="empty", dimensions=[])
    s1, w1, h1 = build_talent_card_svg(empty_talent)
    _parse_svg(s1, w1, h1)
    assert "暂无维度数据" in s1
    assert "暂无足够的社区 Tag 偏移样本" in s1
    assert "暂无可展示的代表 B50 曲目" in s1
    _rasterize_png(s1)

    empty_tier = TierRecommendationReport(
        account_key="empty",
        strategy="auto",
        ds_min=13.0,
        ds_max=13.5,
        tiers=[],
    )
    s2, w2, h2 = build_tier_card_svg(empty_tier)
    _parse_svg(s2, w2, h2)
    assert "当前筛选条件下暂无推荐档位" in s2
    _rasterize_png(s2)

    empty_peer = PeerB50Report(
        account_key="empty",
        target_bucket="12000–13000",
        b35_entries=[],
        b15_entries=[],
    )
    s3, w3, h3 = build_peer_b50_card_svg(empty_peer)
    _parse_svg(s3, w3, h3)
    assert "当前参考层暂无该池作业曲目" in s3
    _rasterize_png(s3)

    bare_chart = CanonicalChart(
        chart_uid="bare:sd:0",
        title="Plain Song",
        chart_type="sd",
        level_index=0,
        ds=8.0,
    )
    bare_fit = ChartFitReport(chart=bare_chart, pool="b35", ds=8.0, personal_diff=8.0)
    s4, w4, h4 = build_chart_fit_card_svg(bare_fit, cover_href=None)
    _parse_svg(s4, w4, h4)
    assert "<image " not in s4
    _rasterize_png(s4)


def test_radar_fragment_circle_and_helpers() -> None:
    report = _sample_talent_report()
    frag = render_radar_svg_fragment(report, cx=300, cy=300, radius=150, theme="circle", id_prefix="emb")
    wrapped = f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600">{frag}</svg>'
    root = ET.fromstring(wrapped)
    assert root.find(".//svg:polygon", SVG_NS) is not None
    assert "emb-poly-grad" in frag

    bars, bh = render_diverging_tag_bars(0, 0, 500, {"星星谱": 0.25, "体力谱": -0.22})
    assert bh > 60
    assert "-0.25" in bars
    assert "+0.22" in bars

    t = truncate_visual("非常非常长的日文和中文混合标题ホラフキパペット", 8.0)
    assert t.endswith("…")
    assert visual_units(t) <= 8.0
    lines = wrap_visual_lines("这是一段很长的推荐结论用于测试自动换行截断行为不会溢出卡片边界", 10.0, max_lines=2)
    assert len(lines) == 2
    assert lines[1].endswith("…")


def test_chart_fit_verdict_tone_matches_engine_thresholds() -> None:
    # -0.20 dividend is "略微偏难" (amber badge), NOT "谨慎避坑" (rose),
    # and bottom banner uses blue tone matching "中性可选" verdict.
    neutral_report = _sample_chart_fit_report(
        personal_dividend=-0.20,
        personal_diff=14.3,
        dimension_impacts={
            "tap": 0.05,
            "slide": -0.06,
            "hold_touch": 0.04,
            "break": -0.08,
            "notes": -0.05,
            "bpm_fast": 0.07,
            "bpm_slow_mid": -0.04,
        },
        tag_impacts={"星星谱": 0.06, "体力谱": -0.09, "高物量": -0.05},
        verdict="中性可选：难度与官方定数接近，按手感正常推进即可",
    )
    svg, w, h = build_chart_fit_card_svg(neutral_report)
    _parse_svg(svg, w, h)
    assert "略微偏难 -0.20" in svg
    assert "谨慎避坑" not in svg
    assert "逆风避坑" not in svg
    assert 'fill="#f0f9ff" stroke="#7dd3fc"' in svg
    _rasterize_png(svg)

    # <= -0.25 aligns with "谨慎避坑" in rose.
    avoid_report = _sample_chart_fit_report(
        personal_dividend=-0.30,
        personal_diff=14.4,
        verdict="谨慎避坑：综合体感高于官方定数，建议先练相关基础再冲",
    )
    svg_avoid, _, _ = build_chart_fit_card_svg(avoid_report)
    _parse_svg(svg_avoid, w, h)
    assert "谨慎避坑 -0.30" in svg_avoid
    assert 'fill="#fff1f2" stroke="#fda4af"' in svg_avoid
    _rasterize_png(svg_avoid)
