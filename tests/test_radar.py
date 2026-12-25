"""Unit tests for the circular 6-axis talent tree radar chart renderer."""

from __future__ import annotations

import builtins
import math
import xml.etree.ElementTree as ET

import pytest

from maimai_recommender_mcp.schema import TalentDimension, TalentTreeReport
from maimai_recommender_mcp.viz import (
    render_talent_radar,
    render_talent_radar_png,
    render_talent_radar_svg,
)
from maimai_recommender_mcp.viz.radar import (
    COLOR_STRENGTH,
    COLOR_TEXT_MUTED,
    COLOR_WEAKNESS,
    _format_personal_diff_offset,
    _truncate_visual,
    _visual_units,
)

SVG_NS = {"svg": "http://www.w3.org/2000/svg"}


def _sample_6d_report(**overrides: object) -> TalentTreeReport:
    base = dict(
        account_key="player_alpha",
        total_rating=14520,
        b35_rating=10164,
        b15_rating=4356,
        b35_floor=288,
        b15_floor=284,
        b35_median=291.5,
        b15_median=290.0,
        top15_avg_ds=13.52,
        avg_fit_diff=13.41,
        sample_scores_count=248,
        dimensions=[
            TalentDimension(key="tap", label="点击底力", score=74.2, bias=0.22, sample_count=80, confidence=0.9),
            TalentDimension(key="slide", label="星星滑键", score=81.0, bias=0.31, sample_count=62, confidence=0.85),
            TalentDimension(key="hold_touch", label="长条触控", score=50.0, bias=0.0, sample_count=45, confidence=0.75),
            TalentDimension(key="break", label="绝赞抗压", score=38.4, bias=-0.18, sample_count=54, confidence=0.8),
            TalentDimension(key="stamina", label="耐力物量", score=31.0, bias=-0.27, sample_count=48, confidence=0.78),
            TalentDimension(key="speed", label="高速爆发", score=64.8, bias=0.14, sample_count=70, confidence=0.88),
        ],
        tag_biases={
            "星星谱": 0.25,
            "体力谱": -0.22,
            "高物量": -0.19,
            "交互": 0.12,
            "绝赞段": -0.08,
        },
        strengths=["星星滑键", "点击底力"],
        weaknesses=["耐力物量", "绝赞抗压"],
    )
    base.update(overrides)
    return TalentTreeReport(**base)


def _parse_svg(svg: str) -> ET.Element:
    assert svg.startswith("<svg ")
    assert svg.endswith("</svg>")
    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    return root


def test_render_6d_svg_structure_and_content() -> None:
    report = _sample_6d_report()
    svg = render_talent_radar_svg(report)
    root = _parse_svg(svg)

    # 5 grid rings (20/40/60/80/100) + 1 highlighted 50-point dashed ring + aura/dots.
    circles = root.findall(".//svg:circle", SVG_NS)
    assert len(circles) >= 6
    dashed_50 = [c for c in circles if c.attrib.get("stroke-dasharray") == "6 4"]
    assert len(dashed_50) == 1

    # Exactly 1 radar polygon with 6 vertices.
    polygons = root.findall(".//svg:polygon", SVG_NS)
    assert len(polygons) == 1
    pts = polygons[0].attrib["points"].split()
    assert len(pts) == 6

    # Header & dynamic title & B35/B15 summary.
    assert "player_alpha" in svg
    assert "个人天赋树 6 维能力画像" in svg
    assert "Rating 14520" in svg
    assert "B35" in svg and "10164" in svg and "地板 288" in svg
    assert "B15" in svg and "4356" in svg and "地板 284" in svg
    assert "样本 248 谱" in svg
    assert "Top15 均定数 13.52" in svg
    assert "均拟合 13.41" in svg

    # Axis names, rounded scores, and personal_diff sign convention.
    assert "点击底力" in svg and "74" in svg and "-0.22" in svg
    assert "星星滑键" in svg and "81" in svg and "-0.31" in svg
    assert "长条触控" in svg and "50" in svg and "0.00" in svg
    assert "绝赞抗压" in svg and "38" in svg and "+0.18" in svg
    assert "耐力物量" in svg and "31" in svg and "+0.27" in svg
    assert "高速爆发" in svg and "65" in svg and "-0.14" in svg

    # Color coding: strength green, weakness coral.
    assert COLOR_STRENGTH in svg
    assert COLOR_WEAKNESS in svg

    # Footer DXRating bonus tags (negative for easier, positive for harder).
    assert "星星谱 -0.25" in svg
    assert "体力谱 +0.22" in svg
    assert "高物量 +0.19" in svg


def test_personal_diff_offset_sign_convention() -> None:
    assert _format_personal_diff_offset(0.22) == ("-0.22", COLOR_STRENGTH, "strength")
    assert _format_personal_diff_offset(-0.18) == ("+0.18", COLOR_WEAKNESS, "weakness")
    assert _format_personal_diff_offset(0.0) == ("0.00", COLOR_TEXT_MUTED, "neutral")
    assert _format_personal_diff_offset(-0.001) == ("0.00", COLOR_TEXT_MUTED, "neutral")
    assert _format_personal_diff_offset(0.001) == ("0.00", COLOR_TEXT_MUTED, "neutral")
    assert _format_personal_diff_offset(math.nan) == ("0.00", COLOR_TEXT_MUTED, "neutral")


def test_edge_case_empty_dimensions() -> None:
    report = TalentTreeReport(
        account_key="newbie",
        total_rating=0,
        b35_rating=0,
        b15_rating=0,
        dimensions=[],
    )
    svg = render_talent_radar_svg(report)
    root = _parse_svg(svg)
    assert root.findall(".//svg:polygon", SVG_NS) == []
    assert "暂无维度数据" in svg
    assert "能力分布均衡" in svg
    assert "personal_diff = fit_diff - bias" in svg


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 7, 8, 10])
def test_edge_case_variable_dimension_counts(count: int) -> None:
    dims = [
        TalentDimension(
            key=f"d{i}",
            label=f"维度{i}",
            score=min(100.0, i * 100.0 / max(count - 1, 1)),
            bias=max(-0.8, min(0.8, (i - count / 2) * 0.15)),
            sample_count=10 + i,
        )
        for i in range(count)
    ]
    report = _sample_6d_report(dimensions=dims, tag_biases={}, strengths=[], weaknesses=[])
    svg = render_talent_radar_svg(report)
    root = _parse_svg(svg)

    polygons = root.findall(".//svg:polygon", SVG_NS)
    if count >= 3:
        assert len(polygons) == 1
        assert len(polygons[0].attrib["points"].split()) == count
    else:
        assert len(polygons) == 0

    for i in range(count):
        assert f"维度{i}" in svg
    assert f"个人天赋树 {count} 维能力画像" in svg


def test_7d_plan_a_radar_geometry_and_png_rendering() -> None:
    dims = [
        TalentDimension(key="tap", label="点击底力 (Tap)", score=72.0, bias=0.20, sample_count=20),
        TalentDimension(key="slide", label="星星滑键 (Slide)", score=81.0, bias=0.31, sample_count=25),
        TalentDimension(key="hold_touch", label="长条触控 (Hold/Touch)", score=54.0, bias=0.05, sample_count=18),
        TalentDimension(key="break", label="绝赞密度 (Break)", score=44.0, bias=-0.08, sample_count=15),
        TalentDimension(key="notes", label="耐力物量 (Notes)", score=49.0, bias=-0.01, sample_count=22),
        TalentDimension(key="bpm_fast", label="高速爆发 (Fast BPM)", score=68.0, bias=0.18, sample_count=19),
        TalentDimension(key="bpm_slow_mid", label="低中速控准 (Slow/Mid BPM)", score=41.0, bias=-0.12, sample_count=21),
    ]
    report = _sample_6d_report(dimensions=dims, strengths=["星星", "高速爆发"], weaknesses=["低中速控准"])
    svg = render_talent_radar_svg(report)
    root = _parse_svg(svg)

    assert "个人天赋树 7 维能力画像" in svg
    assert "6 维" not in svg
    polygons = root.findall(".//svg:polygon", SVG_NS)
    assert len(polygons) == 1
    assert len(polygons[0].attrib["points"].split()) == 7

    # All 7 axis names render cleanly without parenthetical ellipsis clipping.
    for short in ("点击底力", "星星滑键", "长条触控", "绝赞密度", "耐力物量", "高速爆发", "低中速控准"):
        assert short in svg

    # Verify all 7 axis label coordinates (above footer divider y=536) stay inside bounds without overlap.
    axis_texts = [
        el
        for el in root.findall(".//svg:text", SVG_NS)
        if float(el.attrib.get("y", 999)) < 530.0
        and (el.text or "").strip() in ("点击底力", "星星滑键", "长条触控", "绝赞密度", "耐力物量", "高速爆发", "低中速控准")
    ]
    assert len(axis_texts) == 7
    boxes: list[tuple[float, float, float, float]] = []
    for el in axis_texts:
        x = float(el.attrib["x"])
        y = float(el.attrib["y"])
        fs = float(el.attrib["font-size"])
        anchor = el.attrib.get("text-anchor", "start")
        w = _visual_units(el.text or "") * fs
        x0 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
        x1 = x0 + w
        y0 = y - fs
        y1 = y + 18.0  # reserve line 2 below label
        assert x0 >= 12.0 and x1 <= 708.0, f"Label {el.text} out of X bounds: ({x0}, {x1})"
        assert y0 >= 108.0 and y1 <= 534.0, f"Label {el.text} out of Y bounds: ({y0}, {y1})"
        for bx0, by0, bx1, by1 in boxes:
            overlaps = not (x1 <= bx0 or bx1 <= x0 or y1 <= by0 or by1 <= y0)
            assert not overlaps, f"Label {el.text} overlaps another axis label"
        boxes.append((x0, y0, x1, y1))

    # PNG rendering (when Pillow/cairosvg installed) succeeds cleanly for 7 axes.
    png = render_talent_radar_png(report)
    if png is not None:
        assert png.startswith(b"\x89PNG\r\n\x1a\n")


def test_edge_case_extreme_scores_and_biases() -> None:
    dims = [
        TalentDimension(key="min", label="零分项", score=0.0, bias=-0.8, sample_count=5),
        TalentDimension(key="max", label="满分项", score=100.0, bias=0.8, sample_count=5),
        TalentDimension(key="mid", label="中性项", score=50.0, bias=0.0, sample_count=5),
    ]
    report = _sample_6d_report(dimensions=dims)
    svg = render_talent_radar_svg(report)
    root = _parse_svg(svg)
    pts = root.findall(".//svg:polygon", SVG_NS)[0].attrib["points"].split()
    assert len(pts) == 3
    # Zero-score vertex sits exactly at radar center (360.00, 326.00).
    assert pts[0] == "360.00,326.00"
    assert "+0.80" in svg
    assert "-0.80" in svg
    assert "0.00" in svg


def test_xml_special_characters_and_control_chars_escaped() -> None:
    report = _sample_6d_report(
        account_key='A&B <"pro"> \x00\x08\'test\'',
        dimensions=[
            TalentDimension(key="k1", label="A&B<1>", score=70.0, bias=0.1, description='d<&>"'),
            TalentDimension(key="k2", label="C&D", score=60.0, bias=-0.1),
            TalentDimension(key="k3", label="E>F", score=50.0, bias=0.0),
        ],
        tag_biases={"<交互>&\"纵连\"": 0.2},
        strengths=["<强>&项"],
        weaknesses=["弱>项\"x\""],
        notes=["note <with> & chars"],
    )
    svg = render_talent_radar_svg(report)
    _parse_svg(svg)  # Would raise ParseError if anything were unescaped or contained NUL.
    assert "&amp;" in svg
    assert "&lt;" in svg
    assert "&gt;" in svg
    assert "\x00" not in svg
    assert "\x08" not in svg


def test_non_finite_values_constructed_unchecked_do_not_crash() -> None:
    dim_nan = TalentDimension.model_construct(
        key="nan", label="异常项", score=float("nan"), bias=float("inf"), sample_count=0, confidence=0.0, description=""
    )
    report = TalentTreeReport.model_construct(
        account_key="edge",
        total_rating=12000,
        b35_rating=8400,
        b15_rating=3600,
        b35_floor=240,
        b15_floor=230,
        b35_median=245.0,
        b15_median=238.0,
        top15_avg_ds=float("nan"),
        avg_fit_diff=float("inf"),
        sample_scores_count=0,
        dimensions=[dim_nan],
        tag_biases={"异常Tag": float("nan")},
        tag_samples={},
        strengths=[],
        weaknesses=[],
        notes=[],
    )
    svg = render_talent_radar_svg(report)
    _parse_svg(svg)
    assert "nan" not in svg.lower()
    assert "inf" not in svg.lower()


def test_footer_fallback_to_notes_when_no_tags() -> None:
    report = _sample_6d_report(tag_biases={}, notes=["数据样本较少，建议导入全量成绩提升精度"])
    svg = render_talent_radar_svg(report)
    _parse_svg(svg)
    assert "数据样本较少，建议导入全量成绩提升精度" in svg


def test_visual_width_truncation() -> None:
    short = "星星"
    assert _truncate_visual(short, 6.0) == short
    long_text = "非常非常非常非常长的谱面标签名称"
    trunc = _truncate_visual(long_text, 6.5)
    assert trunc.endswith("…")
    assert _visual_units(trunc) <= 6.5


def test_render_talent_radar_fallback_when_optional_backends_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("PIL") or name == "cairosvg":
            raise ImportError(f"Simulated missing {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    report = _sample_6d_report()

    assert render_talent_radar_png(report) is None
    data, mime = render_talent_radar(report)
    assert mime == "image/svg+xml"
    _parse_svg(data.decode("utf-8"))


def test_render_talent_radar_prefers_png_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_png = b"\x89PNG\r\n\x1a\nFAKE"
    monkeypatch.setattr(
        "maimai_recommender_mcp.viz.radar.render_talent_radar_png",
        lambda _report, font_path=None: fake_png,
    )
    data, mime = render_talent_radar(_sample_6d_report())
    assert data == fake_png
    assert mime == "image/png"


def test_font_cache_no_tofu_fallback_and_custom_font_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import subprocess
    from types import SimpleNamespace

    from maimai_recommender_mcp.viz import radar as radar_mod

    radar_mod.clear_font_cache()
    monkeypatch.setattr(radar_mod, "_LINUX_CJK_FONT_CANDIDATES", ())
    calls: list[list[str]] = []

    def fake_run_latin(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(cmd)
        # Simulate Linux returning Latin-only DejaVuSans when no CJK font is installed.
        latin = tmp_path / "DejaVuSans.ttf"
        latin.write_bytes(b"fake")
        return SimpleNamespace(stdout=str(latin))

    monkeypatch.setattr(subprocess, "run", fake_run_latin)
    report = _sample_6d_report()

    # First & second call share @lru_cache (fc-match invoked at most once),
    # and DejaVuSans is rejected so PNG returns None and radar falls back cleanly to SVG.
    assert radar_mod.render_talent_radar_png(report) is None
    data, mime = render_talent_radar(report)
    assert len(calls) == 1
    assert mime == "image/svg+xml"
    _parse_svg(data.decode("utf-8"))

    # Custom font_path overrides missing system CJK font cleanly.
    custom_font = tmp_path / "custom_cjk.ttf"
    custom_font.write_bytes(b"fake-font-bytes")
    assert radar_mod._discover_cjk_font_path(str(custom_font)) == str(custom_font)
    radar_mod.clear_font_cache()
