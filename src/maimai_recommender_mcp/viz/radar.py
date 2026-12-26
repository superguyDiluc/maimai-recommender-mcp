"""Circular N-axis (default 7-axis) talent tree radar chart renderer (pure SVG + optional PNG).

Rendering hierarchy:
- `render_talent_radar_svg(report)`: zero-dependency, pure-Python valid SVG string.
- `render_talent_radar_png(report)`: 2x supersampled dark-card PNG via Pillow (with
  Linux CJK font auto-discovery) or `cairosvg` when installed; returns `None` cleanly
  if neither optional renderer is installed.
- `render_talent_radar(report)`: returns `(image_bytes, mime_type)` preferring
  `"image/png"` and falling back cleanly to `"image/svg+xml"` so MCP `ImageContent`
  always succeeds.

Sign convention (from plan v1.4):
- `personal_diff = fit_diff - bias`
- Strength (`bias > 0`) lowers `personal_diff` -> displayed as negative (e.g. `-0.22`)
  in emerald green.
- Weakness (`bias < 0`) raises `personal_diff` -> displayed as positive (e.g. `+0.18`)
  in coral red.
"""

from __future__ import annotations

import html
import io
import math
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from maimai_recommender_mcp.schema import TalentDimension, TalentTreeReport

# Canvas layout constants (logical pixels; Pillow renders at 2x for supersampling).
CANVAS_WIDTH = 720
CANVAS_HEIGHT = 640
RADAR_CX = 360.0
RADAR_CY = 326.0
RADAR_RADIUS = 152.0
RING_LEVELS = (20, 40, 60, 80, 100)
NEUTRAL_RING = 50
STRENGTH_BIAS_EPS = 0.005

# Dark-card palette.
COLOR_BG_TOP = "#0b1120"
COLOR_BG_MID = "#111a2e"
COLOR_BG_BOT = "#0d1526"
COLOR_CARD_BORDER = "#24324d"
COLOR_DIVIDER = "#1e2c45"
COLOR_RING = "#293855"
COLOR_RING_OUTER = "#3f5378"
COLOR_NEUTRAL_RING = "#58a6ff"
COLOR_SPOKE = "#263550"
COLOR_POLY_STROKE = "#38bdf8"
COLOR_POLY_FILL_RGBA = (56, 189, 248, 72)
COLOR_TEXT_PRIMARY = "#f1f5f9"
COLOR_TEXT_SECONDARY = "#cbd5e1"
COLOR_TEXT_MUTED = "#7b90b2"
COLOR_STRENGTH = "#34d399"  # emerald green
COLOR_STRENGTH_BG = "#0a2e28"
COLOR_STRENGTH_BORDER = "#1f6f5b"
COLOR_STRENGTH_TEXT = "#a7f3d0"
COLOR_WEAKNESS = "#fb7185"  # coral red
COLOR_WEAKNESS_BG = "#3a1724"
COLOR_WEAKNESS_BORDER = "#8f3247"
COLOR_WEAKNESS_TEXT = "#fecdd3"
COLOR_NEUTRAL = "#38bdf8"  # cyan accent
COLOR_NEUTRAL_BG = "#16243d"
COLOR_NEUTRAL_BORDER = "#334b72"
COLOR_NEUTRAL_TEXT = "#cbd5e1"
COLOR_RATING_BG_START = "#0284c7"
COLOR_RATING_BG_END = "#4f46e5"
COLOR_CHIP_BG = "#131f36"
COLOR_CHIP_BORDER = "#253759"

FONT_STACK = (
    "'Noto Sans CJK SC', 'Source Han Sans SC', 'WenQuanYi Micro Hei', "
    "'WenQuanYi Zen Hei', 'Droid Sans Fallback', 'PingFang SC', "
    "'Microsoft YaHei', 'Hiragino Sans GB', ui-sans-serif, system-ui, sans-serif"
)

_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_LINUX_CJK_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "C:/Windows/Fonts/msyh.ttc",
)

_LINUX_LATIN_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
)


@dataclass(frozen=True)
class _Pill:
    text: str
    bg: str
    border: str
    fg: str
    dot: str | None = None


def _clean_text(value: object) -> str:
    """Convert any value to string and strip XML 1.0 illegal control characters."""
    return _XML_INVALID_RE.sub("", str(value))


def _esc(value: object) -> str:
    """Escape dynamic text safely for XML/SVG text and attributes."""
    return html.escape(_clean_text(value), quote=True)


def _clamp_finite(value: float, lo: float, hi: float, default: float = 0.0) -> float:
    """Clamp float to `[lo, hi]`, replacing NaN/inf with `default`."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def _visual_units(text: str) -> float:
    """Estimate text display width in em-units (handles CJK wide characters)."""
    units = 0.0
    for ch in text:
        ea = unicodedata.east_asian_width(ch)
        if ea in ("W", "F"):
            units += 1.04
        elif ch.isupper():
            units += 0.66
        elif ch.isdigit() or ch in "+-":
            units += 0.58
        elif ch.isspace():
            units += 0.30
        else:
            units += 0.54
    return units


def _truncate_visual(text: str, max_units: float) -> str:
    """Truncate text so its estimated visual width fits within `max_units` ems."""
    cleaned = _clean_text(text).strip()
    if _visual_units(cleaned) <= max_units:
        return cleaned
    ellipsis = "…"
    budget = max(0.0, max_units - _visual_units(ellipsis))
    out: list[str] = []
    acc = 0.0
    for ch in cleaned:
        w = _visual_units(ch)
        if acc + w > budget:
            break
        out.append(ch)
        acc += w
    return ("".join(out).rstrip() + ellipsis) if out else ellipsis


def _format_personal_diff_offset(bias: float) -> tuple[str, str, str]:
    """Convert `TalentDimension.bias` into `(offset_str, color, kind)`.

    Since `personal_diff = fit_diff - bias`:
    - `bias > 0` (strength) => negative offset (easier), emerald green.
    - `bias < 0` (weakness) => positive offset (harder), coral red.
    """
    safe_bias = _clamp_finite(bias, -0.8, 0.8, default=0.0)
    diff_offset = -safe_bias
    if abs(diff_offset) < STRENGTH_BIAS_EPS:
        return "0.00", COLOR_TEXT_MUTED, "neutral"
    if diff_offset < 0:
        return f"{diff_offset:.2f}", COLOR_STRENGTH, "strength"
    return f"+{diff_offset:.2f}", COLOR_WEAKNESS, "weakness"


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _axis_angle(index: int, count: int) -> float:
    """Return clockwise angle in radians starting at 12 o'clock (-pi/2)."""
    return -math.pi / 2.0 + (2.0 * math.pi * index) / max(count, 1)


def _polar(cx: float, cy: float, radius: float, angle: float) -> tuple[float, float]:
    return cx + radius * math.cos(angle), cy + radius * math.sin(angle)


def _build_meta_summary(report: TalentTreeReport) -> str:
    """Build compact secondary metadata line for header."""
    parts: list[str] = []
    if report.sample_scores_count > 0:
        parts.append(f"样本 {report.sample_scores_count} 谱")
    if report.top15_avg_ds > 0 and math.isfinite(report.top15_avg_ds):
        parts.append(f"Top15 均定数 {report.top15_avg_ds:.2f}")
    if report.avg_fit_diff is not None and math.isfinite(report.avg_fit_diff):
        parts.append(f"均拟合 {report.avg_fit_diff:.2f}")
    if not parts:
        dim_count = len(report.dimensions)
        return f"{dim_count} 维共有属性画像 · 拟合定数偏移参考" if dim_count > 0 else "个人天赋树 · 拟合定数偏移参考"
    return " · ".join(parts)


def _build_footer_rows(report: TalentTreeReport) -> tuple[list[_Pill], list[_Pill], str | None]:
    """Prepare strength/weakness pills and DXRating tag pills for footer."""
    trait_pills: list[_Pill] = []
    for item in report.strengths[:3]:
        label = _truncate_visual(item, 8.5)
        if label:
            trait_pills.append(
                _Pill(
                    text=label,
                    bg=COLOR_STRENGTH_BG,
                    border=COLOR_STRENGTH_BORDER,
                    fg=COLOR_STRENGTH_TEXT,
                    dot=COLOR_STRENGTH,
                )
            )
    for item in report.weaknesses[:3]:
        label = _truncate_visual(item, 8.5)
        if label:
            trait_pills.append(
                _Pill(
                    text=label,
                    bg=COLOR_WEAKNESS_BG,
                    border=COLOR_WEAKNESS_BORDER,
                    fg=COLOR_WEAKNESS_TEXT,
                    dot=COLOR_WEAKNESS,
                )
            )

    tag_pills: list[_Pill] = []
    if report.tag_biases:
        sorted_tags = sorted(
            report.tag_biases.items(),
            key=lambda kv: (-abs(_clamp_finite(kv[1], -0.8, 0.8)), str(kv[0])),
        )
        for tag_name, tag_bias in sorted_tags[:6]:
            diff_str, color, kind = _format_personal_diff_offset(tag_bias)
            short_tag = _truncate_visual(tag_name, 6.5)
            if not short_tag:
                continue
            if kind == "strength":
                bg, border, fg = COLOR_STRENGTH_BG, COLOR_STRENGTH_BORDER, COLOR_STRENGTH_TEXT
            elif kind == "weakness":
                bg, border, fg = COLOR_WEAKNESS_BG, COLOR_WEAKNESS_BORDER, COLOR_WEAKNESS_TEXT
            else:
                bg, border, fg = COLOR_NEUTRAL_BG, COLOR_NEUTRAL_BORDER, COLOR_NEUTRAL_TEXT
            tag_pills.append(
                _Pill(
                    text=f"{short_tag} {diff_str}",
                    bg=bg,
                    border=border,
                    fg=fg,
                    dot=color if kind != "neutral" else COLOR_TEXT_MUTED,
                )
            )

    fallback_note: str | None = None
    if not tag_pills:
        if report.notes:
            fallback_note = _truncate_visual(report.notes[0], 42.0)
        else:
            fallback_note = "personal_diff = fit_diff - bias（绿=体感更易，红=体感更难）"

    return trait_pills, tag_pills, fallback_note


def _effective_radius_and_label_font(dim_count: int) -> tuple[float, float, float]:
    """Adapt radar radius and label font size smoothly for arbitrary axis counts."""
    if dim_count <= 6:
        return RADAR_RADIUS, 12.5, 11.5
    if dim_count <= 8:
        return 142.0, 11.5, 10.5
    return 134.0, 10.5, 9.5


def _label_geometry(
    cx: float,
    cy: float,
    radius: float,
    angle: float,
    dim_count: int,
) -> tuple[float, float, float, str]:
    """Compute `(lx, line1_y, line2_y, anchor)` avoiding overlaps with outer ring."""
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    side_pad = 24.0 if dim_count <= 6 else 20.0
    line_gap = 18.0 if dim_count <= 6 else 17.0

    if abs(cos_a) < 0.22:
        anchor = "middle"
    elif cos_a > 0:
        anchor = "start"
    else:
        anchor = "end"

    if sin_a < -0.7:
        lx = cx + cos_a * (radius + side_pad)
        base_y = cy + sin_a * (radius + 36.0)
        return lx, base_y - 9.0, base_y + (line_gap - 9.0), anchor
    if sin_a > 0.7:
        lx = cx + cos_a * (radius + side_pad)
        base_y = cy + sin_a * (radius + 26.0)
        return lx, base_y + 1.0, base_y + 1.0 + line_gap, anchor

    lx = cx + cos_a * (radius + side_pad)
    mid_y = cy + sin_a * (radius + side_pad)
    return lx, mid_y - 4.0, mid_y + (line_gap - 4.0), anchor


def _format_diff_offset_for_palette(
    bias: float,
    *,
    strength_color: str,
    weakness_color: str,
    neutral_color: str,
) -> tuple[str, str, str]:
    safe_bias = _clamp_finite(bias, -0.8, 0.8, default=0.0)
    diff_offset = -safe_bias
    if abs(diff_offset) < STRENGTH_BIAS_EPS:
        return "0.00", neutral_color, "neutral"
    if diff_offset < 0:
        return f"{diff_offset:.2f}", strength_color, "strength"
    return f"+{diff_offset:.2f}", weakness_color, "weakness"


def render_radar_svg_fragment(
    report: TalentTreeReport,
    *,
    cx: float,
    cy: float,
    radius: float,
    theme: str = "circle",
    font_family: str | None = None,
    id_prefix: str = "radar",
) -> str:
    """Render an embeddable circular N-axis radar ``<g>`` fragment.

    Supports ``theme="circle"`` (light sky-blue poster aesthetic) and
    ``theme="dark"`` (matching the standalone dark radar card). All internal
    gradient/filter IDs are prefixed with ``id_prefix`` so fragments never
    collide when composed inside larger poster SVGs.
    """
    dims: list[TalentDimension] = list(report.dimensions)
    dim_count = len(dims)
    is_circle = (theme or "circle").strip().lower() == "circle"
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]", "_", id_prefix) or "radar"

    if dim_count <= 6:
        label_font, value_font = 12.5, 11.5
    elif dim_count <= 8:
        label_font, value_font = (12.0, 11.0) if radius >= 165 else (11.5, 10.5)
    else:
        label_font, value_font = 10.5, 9.5

    if is_circle:
        ring_color = "#bae6fd"
        ring_outer = "#38bdf8"
        ring_outer_fill = "#f0f9ff"
        ring_outer_opacity = 0.72
        ring_alt_fill = "#0ea5e9"
        ring_alt_opacity = 0.055
        baseline_color = "#0284c7"
        spoke_color = "#cbe4f8"
        poly_stroke = "#0284c7"
        poly_stroke_w = 2.6
        text_primary = "#0f172a"
        text_secondary = "#334155"
        text_muted = "#64748b"
        strength_col = "#059669"
        weakness_col = "#e11d48"
        neutral_col = "#0ea5e9"
        vertex_ring = "#ffffff"
        center_dot = "#38bdf8"
    else:
        ring_color = COLOR_RING
        ring_outer = COLOR_RING_OUTER
        ring_outer_fill = "#0f172a"
        ring_outer_opacity = 0.38
        ring_alt_fill = "#1e293b"
        ring_alt_opacity = 0.14
        baseline_color = COLOR_NEUTRAL_RING
        spoke_color = COLOR_SPOKE
        poly_stroke = COLOR_POLY_STROKE
        poly_stroke_w = 2.5
        text_primary = COLOR_TEXT_PRIMARY
        text_secondary = COLOR_TEXT_SECONDARY
        text_muted = COLOR_TEXT_MUTED
        strength_col = COLOR_STRENGTH
        weakness_col = COLOR_WEAKNESS
        neutral_col = COLOR_NEUTRAL
        vertex_ring = COLOR_BG_TOP
        center_dot = COLOR_RING_OUTER

    poly_grad_id = f"{safe_prefix}-poly-grad"
    aura_grad_id = f"{safe_prefix}-aura-grad"
    poly_filter_id = f"{safe_prefix}-poly-glow"
    dot_filter_id = f"{safe_prefix}-dot-glow"

    font_attr = ""
    if font_family and font_family.strip():
        cleaned_font = font_family.strip().replace('"', "'")
        font_attr = f' font-family="{_esc(cleaned_font)}, {_esc(FONT_STACK)}"'

    parts: list[str] = [
        f'<g id="{safe_prefix}-root"{font_attr}>',
        "<defs>",
    ]
    if is_circle:
        parts.extend(
            [
                f'  <radialGradient id="{aura_grad_id}" cx="50%" cy="50%" r="50%">',
                '    <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.16"/>',
                '    <stop offset="68%" stop-color="#bae6fd" stop-opacity="0.06"/>',
                '    <stop offset="100%" stop-color="#f8fcff" stop-opacity="0"/>',
                "  </radialGradient>",
                f'  <linearGradient id="{poly_grad_id}" x1="0%" y1="0%" x2="100%" y2="100%">',
                '    <stop offset="0%" stop-color="#0ea5e9" stop-opacity="0.34"/>',
                '    <stop offset="52%" stop-color="#38bdf8" stop-opacity="0.24"/>',
                '    <stop offset="100%" stop-color="#8b5cf6" stop-opacity="0.28"/>',
                "  </linearGradient>",
            ]
        )
    else:
        parts.extend(
            [
                f'  <radialGradient id="{aura_grad_id}" cx="50%" cy="50%" r="50%">',
                '    <stop offset="0%" stop-color="#22d3ee" stop-opacity="0.16"/>',
                '    <stop offset="55%" stop-color="#6366f1" stop-opacity="0.07"/>',
                '    <stop offset="100%" stop-color="#0b1120" stop-opacity="0"/>',
                "  </radialGradient>",
                f'  <linearGradient id="{poly_grad_id}" x1="0%" y1="0%" x2="100%" y2="100%">',
                '    <stop offset="0%" stop-color="#22d3ee" stop-opacity="0.42"/>',
                '    <stop offset="55%" stop-color="#38bdf8" stop-opacity="0.30"/>',
                '    <stop offset="100%" stop-color="#818cf8" stop-opacity="0.34"/>',
                "  </linearGradient>",
                f'  <filter id="{poly_filter_id}" x="-30%" y="-30%" width="160%" height="160%">',
                '    <feGaussianBlur stdDeviation="5" result="blur"/>',
                '    <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>',
                "  </filter>",
                f'  <filter id="{dot_filter_id}" x="-120%" y="-120%" width="340%" height="340%">',
                '    <feGaussianBlur stdDeviation="4" result="blur"/>',
                '    <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>',
                "  </filter>",
            ]
        )
    parts.append("</defs>")

    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius * (1.30 if is_circle else 1.45):.1f}" '
        f'fill="url(#{aura_grad_id})"/>'
    )

    # Concentric circular grid rings (20 / 40 / 60 / 80 / 100).
    for level in RING_LEVELS:
        r = radius * (level / 100.0)
        if level == 100:
            parts.append(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.2f}" '
                f'fill="{ring_outer_fill}" fill-opacity="{ring_outer_opacity:.2f}" '
                f'stroke="{ring_outer}" stroke-width="{1.8 if is_circle else 1.4}"/>'
            )
        elif level in (40, 80):
            parts.append(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.2f}" '
                f'fill="{ring_alt_fill}" fill-opacity="{ring_alt_opacity:.3f}" '
                f'stroke="{ring_color}" stroke-width="{1.2 if is_circle else 1.0}"/>'
            )
        else:
            parts.append(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.2f}" '
                f'fill="none" stroke="{ring_color}" stroke-width="{1.1 if is_circle else 1.0}"/>'
            )

    # Highlighted 50-point neutral baseline ring.
    r50 = radius * (NEUTRAL_RING / 100.0)
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r50:.2f}" '
        f'fill="none" stroke="{baseline_color}" stroke-width="1.6" '
        'stroke-opacity="0.72" stroke-dasharray="6 4"/>'
    )

    if is_circle:
        tick_angle = -math.pi / 2.0 + math.radians(18.0)
        for level in RING_LEVELS:
            r_inside = max(10.0, radius * (level / 100.0) - 9.5)
            tx, ty = _polar(cx, cy, r_inside, tick_angle)
            parts.append(
                f'<text x="{tx:.1f}" y="{ty + 3.2:.1f}" text-anchor="middle" '
                f'fill="{text_muted}" font-size="9.5" font-weight="600" opacity="0.82">{level}</text>'
            )
        t50_x, t50_y = _polar(cx, cy, max(10.0, r50 - 9.5), -math.pi / 2.0 - math.radians(18.0))
        parts.append(
            f'<text x="{t50_x:.1f}" y="{t50_y + 3.2:.1f}" text-anchor="middle" '
            f'fill="{baseline_color}" font-size="9.5" font-weight="700" opacity="0.92">50</text>'
        )
    else:
        for level in RING_LEVELS:
            r = radius * (level / 100.0)
            parts.append(
                f'<text x="{cx + 6:.1f}" y="{cy - r + 11:.1f}" '
                f'fill="{text_muted}" font-size="9.5" opacity="0.82">{level}</text>'
            )
        parts.append(
            f'<text x="{cx - 6:.1f}" y="{cy - r50 - 4:.1f}" text-anchor="end" '
            f'fill="{baseline_color}" font-size="9.5" font-weight="700" opacity="0.92">50</text>'
        )

    if dim_count == 0:
        parts.extend(
            [
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="{text_muted}"/>',
                f'<text x="{cx:.1f}" y="{cy + 24:.1f}" text-anchor="middle" '
                f'fill="{text_secondary}" font-size="14" font-weight="700">暂无维度数据</text>',
                f'<text x="{cx:.1f}" y="{cy + 44:.1f}" text-anchor="middle" '
                f'fill="{text_muted}" font-size="11.5">同步成绩后自动生成多维能力画像</text>',
            ]
        )
    else:
        vertices: list[tuple[float, float, float, TalentDimension]] = []
        for idx, dim in enumerate(dims):
            angle = _axis_angle(idx, dim_count)
            ox, oy = _polar(cx, cy, radius, angle)
            parts.append(
                f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{ox:.2f}" y2="{oy:.2f}" '
                f'stroke="{spoke_color}" stroke-width="{1.3 if is_circle else 1.1}"/>'
            )
            score_clamped = _clamp_finite(dim.score, 0.0, 100.0, default=50.0)
            vx, vy = _polar(cx, cy, radius * (score_clamped / 100.0), angle)
            vertices.append((vx, vy, angle, dim))

        poly_filter_attr = "" if is_circle else f' filter="url(#{poly_filter_id})"'
        dot_filter_attr = "" if is_circle else f' filter="url(#{dot_filter_id})"'

        if dim_count >= 3:
            points_str = " ".join(f"{vx:.2f},{vy:.2f}" for vx, vy, _, _ in vertices)
            parts.append(
                f'<polygon points="{points_str}" fill="url(#{poly_grad_id})" '
                f'stroke="{poly_stroke}" stroke-width="{poly_stroke_w}" '
                f'stroke-linejoin="round"{poly_filter_attr}/>'
            )
        elif dim_count == 2:
            (x1, y1, _, _), (x2, y2, _, _) = vertices[0], vertices[1]
            parts.append(
                f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
                f'stroke="{poly_stroke}" stroke-width="2.6" '
                f'stroke-linecap="round"{poly_filter_attr}/>'
            )

        for vx, vy, _, dim in vertices:
            diff_str, color, kind = _format_diff_offset_for_palette(
                dim.bias,
                strength_color=strength_col,
                weakness_color=weakness_col,
                neutral_color=text_muted,
            )
            vcolor = neutral_col if kind == "neutral" else color
            tooltip = (
                f"{dim.label}: {_format_score(dim.score)} / 100 | "
                f"personal_diff {diff_str} | n={dim.sample_count}"
            )
            parts.extend(
                [
                    "<g>",
                    f"  <title>{_esc(tooltip)}</title>",
                    f'  <circle cx="{vx:.2f}" cy="{vy:.2f}" r="9.5" fill="{vcolor}" fill-opacity="0.22"/>',
                    f'  <circle cx="{vx:.2f}" cy="{vy:.2f}" r="5.5" fill="{vcolor}" '
                    f'stroke="{vertex_ring}" stroke-width="{2.0 if is_circle else 1.4}"{dot_filter_attr}/>',
                    f'  <circle cx="{vx:.2f}" cy="{vy:.2f}" r="1.9" fill="#ffffff"/>',
                    "</g>",
                ]
            )

        for _, _, angle, dim in vertices:
            lx, y1, y2, anchor = _label_geometry(cx, cy, radius, angle, dim_count)
            max_label_units = 9.5 if dim_count <= 6 else 8.2
            name = _format_axis_label(dim.label or dim.key, max_label_units, compact=(dim_count >= 7))
            score_text = _format_score(dim.score)
            diff_str, diff_color, _ = _format_diff_offset_for_palette(
                dim.bias,
                strength_color=strength_col,
                weakness_color=weakness_col,
                neutral_color=text_muted,
            )
            parts.extend(
                [
                    f'<text x="{lx:.1f}" y="{y1:.1f}" text-anchor="{anchor}" '
                    f'fill="{text_primary}" font-size="{label_font:.1f}" font-weight="700">'
                    f"{_esc(name)}</text>",
                    f'<text x="{lx:.1f}" y="{y2:.1f}" text-anchor="{anchor}" '
                    f'font-size="{value_font:.1f}" font-weight="700">'
                    f'<tspan fill="{text_secondary}">{_esc(score_text)}</tspan>'
                    f'<tspan fill="{text_muted}"> · </tspan>'
                    f'<tspan fill="{diff_color}">{_esc(diff_str)}</tspan>'
                    "</text>",
                ]
            )

    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.4" fill="{center_dot}"/>')
    parts.append("</g>")
    return "\n".join(parts)


def _format_axis_label(raw_label: str, max_units: float, *, compact: bool = False) -> str:
    """Display compact axis label, dropping parenthetical suffix cleanly when compact or too wide."""
    cleaned = _clean_text(raw_label).strip()
    if compact:
        shortened = re.sub(r"\s*[（(][^()（）]*[）)]\s*$", "", cleaned).strip()
        if shortened:
            cleaned = shortened
    if _visual_units(cleaned) <= max_units:
        return cleaned
    shortened = re.sub(r"\s*[（(][^()（）]*[）)]\s*$", "", cleaned).strip()
    if shortened and _visual_units(shortened) <= max_units:
        return shortened
    return _truncate_visual(shortened or cleaned, max_units)


def _format_score(score: float) -> str:
    safe = _clamp_finite(score, 0.0, 100.0, default=50.0)
    return str(int(round(safe)))


def _build_svg_pills(
    pills: list[_Pill],
    start_x: float,
    y: float,
    max_x: float,
    height: float = 22.0,
    font_size: float = 11.0,
    gap: float = 7.0,
) -> list[str]:
    elems: list[str] = []
    cur_x = start_x
    for pill in pills:
        text_w = _visual_units(pill.text) * font_size
        dot_pad = 13.0 if pill.dot else 0.0
        pill_w = max(44.0, text_w + dot_pad + 18.0)
        if cur_x + pill_w > max_x:
            break
        elems.append(
            f'<rect x="{cur_x:.1f}" y="{y:.1f}" width="{pill_w:.1f}" height="{height:.1f}" '
            f'rx="{height / 2:.1f}" fill="{pill.bg}" stroke="{pill.border}" stroke-width="1"/>'
        )
        tx = cur_x + 9.0
        if pill.dot:
            elems.append(
                f'<circle cx="{cur_x + 11.5:.1f}" cy="{y + height / 2:.1f}" r="3" fill="{pill.dot}"/>'
            )
            tx = cur_x + 19.0
        elems.append(
            f'<text x="{tx:.1f}" y="{y + height / 2 + font_size * 0.35:.1f}" '
            f'fill="{pill.fg}" font-size="{font_size:.1f}" font-weight="600">{_esc(pill.text)}</text>'
        )
        cur_x += pill_w + gap
    return elems


def render_talent_radar_svg(report: TalentTreeReport) -> str:
    """Render a high-contrast dark-card circular radar chart as valid SVG.

    Pure Python with zero external dependencies. Safely escapes XML-special characters
    and gracefully handles empty, single-axis, dual-axis, or >6-axis dimension lists.
    """
    dims: list[TalentDimension] = list(report.dimensions)
    dim_count = len(dims)
    radius, label_font, value_font = _effective_radius_and_label_font(dim_count)

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {CANVAS_WIDTH} {CANVAS_HEIGHT}" '
        f'width="{CANVAS_WIDTH}" height="{CANVAS_HEIGHT}" role="img" '
        f'aria-label="Talent Tree Radar - {_esc(report.account_key)}">',
        "<defs>",
        f'  <linearGradient id="bg-grad" x1="0%" y1="0%" x2="100%" y2="100%">',
        f'    <stop offset="0%" stop-color="{COLOR_BG_TOP}"/>',
        f'    <stop offset="52%" stop-color="{COLOR_BG_MID}"/>',
        f'    <stop offset="100%" stop-color="{COLOR_BG_BOT}"/>',
        "  </linearGradient>",
        f'  <radialGradient id="aura-grad" cx="50%" cy="50%" r="50%">',
        '    <stop offset="0%" stop-color="#22d3ee" stop-opacity="0.16"/>',
        '    <stop offset="55%" stop-color="#6366f1" stop-opacity="0.07"/>',
        '    <stop offset="100%" stop-color="#0b1120" stop-opacity="0"/>',
        "  </radialGradient>",
        '  <linearGradient id="poly-grad" x1="0%" y1="0%" x2="100%" y2="100%">',
        '    <stop offset="0%" stop-color="#22d3ee" stop-opacity="0.42"/>',
        '    <stop offset="55%" stop-color="#38bdf8" stop-opacity="0.30"/>',
        '    <stop offset="100%" stop-color="#818cf8" stop-opacity="0.34"/>',
        "  </linearGradient>",
        '  <linearGradient id="rating-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        f'    <stop offset="0%" stop-color="{COLOR_RATING_BG_START}"/>',
        f'    <stop offset="100%" stop-color="{COLOR_RATING_BG_END}"/>',
        "  </linearGradient>",
        '  <linearGradient id="divider-grad" x1="0%" y1="0%" x2="100%" y2="0%">',
        '    <stop offset="0%" stop-color="#1e2c45" stop-opacity="0.2"/>',
        '    <stop offset="50%" stop-color="#334b72" stop-opacity="0.9"/>',
        '    <stop offset="100%" stop-color="#1e2c45" stop-opacity="0.2"/>',
        "  </linearGradient>",
        '  <filter id="poly-glow" x="-30%" y="-30%" width="160%" height="160%">',
        '    <feGaussianBlur stdDeviation="5" result="blur"/>',
        '    <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>',
        "  </filter>",
        '  <filter id="dot-glow" x="-120%" y="-120%" width="340%" height="340%">',
        '    <feGaussianBlur stdDeviation="4" result="blur"/>',
        '    <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>',
        "  </filter>",
        "  <style>",
        f"    text {{ font-family: {FONT_STACK}; }}",
        "  </style>",
        "</defs>",
        # Card background and ambient aura.
        f'<rect x="6" y="6" width="{CANVAS_WIDTH - 12}" height="{CANVAS_HEIGHT - 12}" rx="20" '
        f'fill="url(#bg-grad)" stroke="{COLOR_CARD_BORDER}" stroke-width="1.5"/>',
        f'<circle cx="{RADAR_CX:.1f}" cy="{RADAR_CY:.1f}" r="{radius * 1.45:.1f}" fill="url(#aura-grad)"/>',
    ]

    # Header: eyebrow + account + rating pill.
    header_title = f"MAIMAI DX · 个人天赋树 {dim_count} 维能力画像"
    parts.extend(
        [
            '<circle cx="34" cy="34" r="3.5" fill="#22d3ee"/>',
            '<text x="44" y="38" fill="#7dd3fc" font-size="11" font-weight="600" '
            f'letter-spacing="0.8">{_esc(header_title)}</text>',
        ]
    )

    account_display = _truncate_visual(report.account_key or "Player", 14.0)
    account_w = _visual_units(account_display) * 20.0
    parts.append(
        f'<text x="30" y="67" fill="{COLOR_TEXT_PRIMARY}" font-size="20" font-weight="700">'
        f"{_esc(account_display)}</text>"
    )

    rating_label = f"Rating {max(0, int(report.total_rating))}"
    rating_pill_x = min(318.0, 30.0 + account_w + 14.0)
    rating_pill_w = max(92.0, _visual_units(rating_label) * 12.0 + 22.0)
    parts.extend(
        [
            f'<rect x="{rating_pill_x:.1f}" y="47" width="{rating_pill_w:.1f}" height="25" '
            'rx="12.5" fill="url(#rating-grad)"/>',
            f'<text x="{rating_pill_x + rating_pill_w / 2:.1f}" y="63.5" text-anchor="middle" '
            f'fill="#ffffff" font-size="12" font-weight="700">{_esc(rating_label)}</text>',
        ]
    )

    # Header right: B35 & B15 compact cards.
    for box_x, pool_label, pool_rating, pool_floor, accent in (
        (454, "B35", report.b35_rating, report.b35_floor, "#38bdf8"),
        (576, "B15", report.b15_rating, report.b15_floor, "#a78bfa"),
    ):
        parts.extend(
            [
                f'<rect x="{box_x}" y="26" width="114" height="48" rx="10" '
                f'fill="{COLOR_CHIP_BG}" stroke="{COLOR_CHIP_BORDER}" stroke-width="1"/>',
                f'<rect x="{box_x}" y="35" width="3" height="30" rx="1.5" fill="{accent}"/>',
                f'<text x="{box_x + 12}" y="44" fill="{accent}" font-size="10.5" '
                f'font-weight="700">{pool_label}</text>',
                f'<text x="{box_x + 102}" y="45" text-anchor="end" fill="{COLOR_TEXT_PRIMARY}" '
                f'font-size="14" font-weight="700">{max(0, int(pool_rating))}</text>',
                f'<text x="{box_x + 12}" y="63" fill="{COLOR_TEXT_MUTED}" font-size="10.5">'
                f'地板 {max(0, int(pool_floor))}</text>',
            ]
        )

    # Sub-header meta line + mini legend.
    meta_summary = _build_meta_summary(report)
    parts.extend(
        [
            f'<text x="30" y="94" fill="{COLOR_TEXT_MUTED}" font-size="11">{_esc(meta_summary)}</text>',
            f'<circle cx="496" cy="90" r="3.2" fill="{COLOR_STRENGTH}"/>',
            f'<text x="504" y="94" fill="{COLOR_TEXT_SECONDARY}" font-size="10.5">强项 (-)</text>',
            f'<circle cx="566" cy="90" r="3.2" fill="{COLOR_WEAKNESS}"/>',
            f'<text x="574" y="94" fill="{COLOR_TEXT_SECONDARY}" font-size="10.5">短板 (+)</text>',
            f'<line x1="630" y1="90" x2="646" y2="90" stroke="{COLOR_NEUTRAL_RING}" '
            'stroke-width="1.6" stroke-dasharray="4 3"/>',
            f'<text x="651" y="94" fill="{COLOR_TEXT_SECONDARY}" font-size="10.5">50 基准</text>',
            '<line x1="28" y1="106" x2="692" y2="106" stroke="url(#divider-grad)" stroke-width="1"/>',
        ]
    )

    # Embed dark-theme radar fragment (identical geometry & styling to legacy card).
    parts.append(
        render_radar_svg_fragment(
            report,
            cx=RADAR_CX,
            cy=RADAR_CY,
            radius=radius,
            theme="dark",
            id_prefix="standalone",
        )
    )

    # Footer section.
    trait_pills, tag_pills, fallback_note = _build_footer_rows(report)
    parts.append(
        '<line x1="28" y1="536" x2="692" y2="536" stroke="url(#divider-grad)" stroke-width="1"/>'
    )

    parts.append(
        f'<text x="30" y="566" fill="{COLOR_TEXT_MUTED}" font-size="11" font-weight="600">特征</text>'
    )
    if trait_pills:
        parts.extend(_build_svg_pills(trait_pills, start_x=68.0, y=551.0, max_x=692.0))
    else:
        parts.append(
            f'<text x="68" y="566" fill="{COLOR_TEXT_SECONDARY}" font-size="11.5">'
            "能力分布均衡，暂无显著强弱项</text>"
        )

    parts.append(
        f'<text x="30" y="599" fill="{COLOR_TEXT_MUTED}" font-size="11" font-weight="600">Tag</text>'
    )
    if tag_pills:
        parts.extend(_build_svg_pills(tag_pills, start_x=68.0, y=584.0, max_x=692.0))
    elif fallback_note:
        parts.append(
            f'<text x="68" y="599" fill="{COLOR_TEXT_MUTED}" font-size="11.5">'
            f"{_esc(fallback_note)}</text>"
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _is_likely_cjk_font(path: str) -> bool:
    """Reject known Latin-only fallback fonts to prevent rendering tofu squares for CJK text."""
    name = os.path.basename(path).lower()
    if any(
        marker in name
        for marker in (
            "cjk",
            "han",
            "wqy",
            "droidsansfallback",
            "pingfang",
            "msyh",
            "yahei",
            "hiragino",
            "heiti",
            "song",
            "ming",
            "uming",
            "ukai",
            "simsun",
            "simhei",
            "sarasa",
            "lxgw",
            "misans",
            "harmonyos",
        )
    ):
        return True
    if any(
        latin in name
        for latin in ("dejavu", "liberation", "freesans", "freefont", "urw", "nimbus", "cantarell")
    ):
        return False
    if "notosans" in name and not any(tag in name for tag in ("cjk", "sc", "tc", "jp")):
        return False
    return True


@lru_cache(maxsize=1)
def _discover_system_cjk_font_path() -> str | None:
    """Cached auto-discovery of an installed CJK font (never falls back to Latin-only fonts)."""
    for path in _LINUX_CJK_FONT_CANDIDATES:
        if os.path.isfile(path):
            return path
    try:
        proc = subprocess.run(
            ["fc-match", "-f", "%{file}", ":lang=zh"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        candidate = proc.stdout.strip()
        if candidate and os.path.isfile(candidate) and _is_likely_cjk_font(candidate):
            return candidate
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def clear_font_cache() -> None:
    """Clear the cached CJK font discovery result (useful for tests)."""
    _discover_system_cjk_font_path.cache_clear()


def _discover_cjk_font_path(font_path: str | None = None) -> str | None:
    """Return custom `font_path` if provided and readable, else cached system CJK font."""
    if font_path:
        cleaned = font_path.strip()
        if cleaned and os.path.isfile(cleaned):
            return cleaned
    return _discover_system_cjk_font_path()


def _load_pil_font(image_font_cls: Any, font_path: str | None, size: int) -> Any:
    if font_path:
        try:
            return image_font_cls.truetype(font_path, size=size)
        except OSError:
            pass
    try:
        return image_font_cls.load_default(size=size)
    except TypeError:
        return image_font_cls.load_default()


def _draw_dashed_circle(
    draw: Any,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int, int],
    width: int,
    dash_deg: float = 6.0,
    gap_deg: float = 4.0,
) -> None:
    bbox = (cx - radius, cy - radius, cx + radius, cy + radius)
    angle = 0.0
    step = dash_deg + gap_deg
    while angle < 360.0:
        draw.arc(bbox, start=angle, end=min(360.0, angle + dash_deg), fill=color, width=width)
        angle += step


def _render_png_with_pillow(
    report: TalentTreeReport,
    *,
    font_path: str | None = None,
) -> bytes | None:
    """Render a 2x supersampled PNG with Pillow; returns `None` if Pillow or CJK font is absent."""
    resolved_font = _discover_cjk_font_path(font_path)
    if resolved_font is None:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
    except ImportError:
        return None

    scale = 2
    w, h = CANVAS_WIDTH * scale, CANVAS_HEIGHT * scale
    cx, cy = RADAR_CX * scale, RADAR_CY * scale
    dims: list[TalentDimension] = list(report.dimensions)
    dim_count = len(dims)
    base_radius, label_font_pt, value_font_pt = _effective_radius_and_label_font(dim_count)
    radius = base_radius * scale

    f_eyebrow = _load_pil_font(ImageFont, resolved_font, 11 * scale)
    f_title = _load_pil_font(ImageFont, resolved_font, 20 * scale)
    f_rating = _load_pil_font(ImageFont, resolved_font, 12 * scale)
    f_chip_lg = _load_pil_font(ImageFont, resolved_font, 14 * scale)
    f_chip_sm = _load_pil_font(ImageFont, resolved_font, 10 * scale)
    f_meta = _load_pil_font(ImageFont, resolved_font, 11 * scale)
    f_tick = _load_pil_font(ImageFont, resolved_font, 9 * scale)
    f_label = _load_pil_font(ImageFont, resolved_font, int(round(label_font_pt * scale)))
    f_value = _load_pil_font(ImageFont, resolved_font, int(round(value_font_pt * scale)))
    f_pill = _load_pil_font(ImageFont, resolved_font, 11 * scale)

    # Vertical gradient backdrop.
    img = Image.new("RGBA", (w, h), (*_hex_to_rgb(COLOR_BG_TOP), 255))
    bg_draw = ImageDraw.Draw(img)
    r1, g1, b1 = _hex_to_rgb(COLOR_BG_TOP)
    r2, g2, b2 = _hex_to_rgb(COLOR_BG_MID)
    for y_row in range(h):
        t = y_row / max(h - 1, 1)
        mix = 1.0 - abs(t - 0.5) * 2.0
        col = (
            int(r1 + (r2 - r1) * mix),
            int(g1 + (g2 - g1) * mix),
            int(b1 + (b2 - b1) * mix),
            255,
        )
        bg_draw.line([(0, y_row), (w, y_row)], fill=col)

    # Rounded card border mask.
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(
        (6 * scale, 6 * scale, w - 6 * scale, h - 6 * scale),
        radius=20 * scale,
        outline=(*_hex_to_rgb(COLOR_CARD_BORDER), 255),
        width=int(1.5 * scale),
    )

    # Subtle ambient glow behind radar.
    glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    ar = radius * 1.15
    gd.ellipse((cx - ar, cy - ar, cx + ar, cy + ar), fill=(34, 211, 238, 30))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=34 * scale))
    img = Image.alpha_composite(img, glow_layer)

    draw = ImageDraw.Draw(overlay)

    # Header left.
    draw.ellipse(
        (30.5 * scale, 30.5 * scale, 37.5 * scale, 37.5 * scale),
        fill=(34, 211, 238, 255),
    )
    draw.text(
        (44 * scale, 28 * scale),
        f"MAIMAI DX · 个人天赋树 {dim_count} 维能力画像",
        font=f_eyebrow,
        fill=(125, 211, 252, 255),
    )
    account_display = _truncate_visual(report.account_key or "Player", 14.0)
    draw.text(
        (30 * scale, 47 * scale),
        account_display,
        font=f_title,
        fill=(*_hex_to_rgb(COLOR_TEXT_PRIMARY), 255),
    )
    account_w = _visual_units(account_display) * 20.0
    rating_label = f"Rating {max(0, int(report.total_rating))}"
    rx = min(318.0, 30.0 + account_w + 14.0) * scale
    rw = max(92.0, _visual_units(rating_label) * 12.0 + 22.0) * scale
    draw.rounded_rectangle(
        (rx, 47 * scale, rx + rw, 72 * scale),
        radius=12 * scale,
        fill=(*_hex_to_rgb(COLOR_RATING_BG_START), 255),
    )
    draw.text(
        (rx + rw / 2, 59.5 * scale),
        rating_label,
        font=f_rating,
        fill=(255, 255, 255, 255),
        anchor="mm",
    )

    # Header right chips.
    for box_x, pool_label, pool_rating, pool_floor, accent in (
        (454, "B35", report.b35_rating, report.b35_floor, "#38bdf8"),
        (576, "B15", report.b15_rating, report.b15_floor, "#a78bfa"),
    ):
        bx = box_x * scale
        draw.rounded_rectangle(
            (bx, 26 * scale, bx + 114 * scale, 74 * scale),
            radius=10 * scale,
            fill=(*_hex_to_rgb(COLOR_CHIP_BG), 255),
            outline=(*_hex_to_rgb(COLOR_CHIP_BORDER), 255),
            width=scale,
        )
        draw.rounded_rectangle(
            (bx, 35 * scale, bx + 3 * scale, 65 * scale),
            radius=2 * scale,
            fill=(*_hex_to_rgb(accent), 255),
        )
        draw.text(
            (bx + 12 * scale, 34 * scale),
            pool_label,
            font=f_chip_sm,
            fill=(*_hex_to_rgb(accent), 255),
        )
        draw.text(
            (bx + 102 * scale, 41 * scale),
            str(max(0, int(pool_rating))),
            font=f_chip_lg,
            fill=(*_hex_to_rgb(COLOR_TEXT_PRIMARY), 255),
            anchor="rm",
        )
        draw.text(
            (bx + 12 * scale, 53 * scale),
            f"地板 {max(0, int(pool_floor))}",
            font=f_chip_sm,
            fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255),
        )

    # Meta line & divider.
    draw.text(
        (30 * scale, 84 * scale),
        _build_meta_summary(report),
        font=f_meta,
        fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255),
    )
    draw.ellipse(
        (493 * scale, 87 * scale, 499 * scale, 93 * scale),
        fill=(*_hex_to_rgb(COLOR_STRENGTH), 255),
    )
    draw.text((504 * scale, 84 * scale), "强项 (-)", font=f_chip_sm, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255))
    draw.ellipse(
        (563 * scale, 87 * scale, 569 * scale, 93 * scale),
        fill=(*_hex_to_rgb(COLOR_WEAKNESS), 255),
    )
    draw.text((574 * scale, 84 * scale), "短板 (+)", font=f_chip_sm, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255))
    draw.line(
        [(630 * scale, 90 * scale), (646 * scale, 90 * scale)],
        fill=(*_hex_to_rgb(COLOR_NEUTRAL_RING), 220),
        width=2 * scale,
    )
    draw.text((651 * scale, 84 * scale), "50 基准", font=f_chip_sm, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255))
    draw.line(
        [(28 * scale, 106 * scale), (692 * scale, 106 * scale)],
        fill=(*_hex_to_rgb(COLOR_DIVIDER), 255),
        width=scale,
    )

    # Concentric grid rings.
    for level in RING_LEVELS:
        r = radius * (level / 100.0)
        bbox = (cx - r, cy - r, cx + r, cy + r)
        if level == 100:
            draw.ellipse(
                bbox,
                fill=(15, 23, 42, 98),
                outline=(*_hex_to_rgb(COLOR_RING_OUTER), 255),
                width=int(1.4 * scale),
            )
        else:
            fill = (30, 41, 59, 36) if level in (40, 80) else None
            draw.ellipse(
                bbox,
                fill=fill,
                outline=(*_hex_to_rgb(COLOR_RING), 255),
                width=scale,
            )

    r50 = radius * (NEUTRAL_RING / 100.0)
    _draw_dashed_circle(
        draw,
        cx,
        cy,
        r50,
        (*_hex_to_rgb(COLOR_NEUTRAL_RING), 190),
        width=int(1.6 * scale),
    )

    for level in RING_LEVELS:
        r = radius * (level / 100.0)
        draw.text(
            (cx + 5 * scale, cy - r + 2 * scale),
            str(level),
            font=f_tick,
            fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 200),
        )
    draw.text(
        (cx + 5 * scale, cy - r50 - 13 * scale),
        "50",
        font=f_tick,
        fill=(*_hex_to_rgb(COLOR_NEUTRAL_RING), 230),
    )

    if dim_count == 0:
        draw.ellipse((cx - 4 * scale, cy - 4 * scale, cx + 4 * scale, cy + 4 * scale), fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255))
        draw.text((cx, cy + 20 * scale), "暂无维度数据", font=f_chip_lg, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255), anchor="mm")
    else:
        vertices: list[tuple[float, float, float, TalentDimension]] = []
        for idx, dim in enumerate(dims):
            angle = _axis_angle(idx, dim_count)
            ox, oy = _polar(cx, cy, radius, angle)
            draw.line([(cx, cy), (ox, oy)], fill=(*_hex_to_rgb(COLOR_SPOKE), 255), width=scale)
            score_clamped = _clamp_finite(dim.score, 0.0, 100.0, default=50.0)
            vx, vy = _polar(cx, cy, radius * (score_clamped / 100.0), angle)
            vertices.append((vx, vy, angle, dim))

        poly_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        pd = ImageDraw.Draw(poly_layer)
        pts = [(vx, vy) for vx, vy, _, _ in vertices]
        if dim_count >= 3:
            pd.polygon(pts, fill=COLOR_POLY_FILL_RGBA)
            pd.line(pts + [pts[0]], fill=(*_hex_to_rgb(COLOR_POLY_STROKE), 255), width=int(2.5 * scale), joint="curve")
        elif dim_count == 2:
            pd.line(pts, fill=(*_hex_to_rgb(COLOR_POLY_STROKE), 255), width=int(2.6 * scale))
        overlay = Image.alpha_composite(overlay, poly_layer)
        draw = ImageDraw.Draw(overlay)

        # Vertices & labels.
        for vx, vy, angle, dim in vertices:
            diff_str, diff_color, _ = _format_personal_diff_offset(dim.bias)
            vhex = COLOR_NEUTRAL if diff_color == COLOR_TEXT_MUTED else diff_color
            vrgb = _hex_to_rgb(vhex)
            draw.ellipse((vx - 9 * scale, vy - 9 * scale, vx + 9 * scale, vy + 9 * scale), fill=(*vrgb, 55))
            draw.ellipse(
                (vx - 5.2 * scale, vy - 5.2 * scale, vx + 5.2 * scale, vy + 5.2 * scale),
                fill=(*vrgb, 255),
                outline=(*_hex_to_rgb(COLOR_BG_TOP), 255),
                width=scale,
            )
            draw.ellipse((vx - 2 * scale, vy - 2 * scale, vx + 2 * scale, vy + 2 * scale), fill=(248, 250, 252, 255))

            lx, y1, y2, anchor = _label_geometry(RADAR_CX, RADAR_CY, base_radius, angle, dim_count)
            pil_anchor_h = {"middle": "m", "start": "l", "end": "r"}[anchor]
            max_label_units = 9.5 if dim_count <= 6 else 8.2
            name = _format_axis_label(dim.label or dim.key, max_label_units, compact=(dim_count >= 7))
            draw.text(
                (lx * scale, y1 * scale),
                name,
                font=f_label,
                fill=(*_hex_to_rgb(COLOR_TEXT_PRIMARY), 255),
                anchor=f"{pil_anchor_h}s",
            )
            score_text = _format_score(dim.score)
            sep_text = " · "
            w_score = draw.textlength(score_text, font=f_value)
            w_sep = draw.textlength(sep_text, font=f_value)
            w_diff = draw.textlength(diff_str, font=f_value)
            total_w = w_score + w_sep + w_diff
            if anchor == "middle":
                sx = lx * scale - total_w / 2.0
            elif anchor == "end":
                sx = lx * scale - total_w
            else:
                sx = lx * scale
            draw.text((sx, y2 * scale), score_text, font=f_value, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255), anchor="ls")
            draw.text((sx + w_score, y2 * scale), sep_text, font=f_value, fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255), anchor="ls")
            draw.text((sx + w_score + w_sep, y2 * scale), diff_str, font=f_value, fill=(*_hex_to_rgb(diff_color), 255), anchor="ls")

    # Footer.
    trait_pills, tag_pills, fallback_note = _build_footer_rows(report)
    draw.line(
        [(28 * scale, 536 * scale), (692 * scale, 536 * scale)],
        fill=(*_hex_to_rgb(COLOR_DIVIDER), 255),
        width=scale,
    )

    def _draw_pil_pills(pills: list[_Pill], y_logical: float) -> None:
        cur_x = 68.0 * scale
        max_x = 692.0 * scale
        ph = 22.0 * scale
        py = y_logical * scale
        for pill in pills:
            tw = draw.textlength(pill.text, font=f_pill)
            dot_pad = 13.0 * scale if pill.dot else 0.0
            pw = max(44.0 * scale, tw + dot_pad + 18.0 * scale)
            if cur_x + pw > max_x:
                break
            draw.rounded_rectangle(
                (cur_x, py, cur_x + pw, py + ph),
                radius=ph / 2.0,
                fill=(*_hex_to_rgb(pill.bg), 255),
                outline=(*_hex_to_rgb(pill.border), 255),
                width=scale,
            )
            tx = cur_x + 9.0 * scale
            if pill.dot:
                draw.ellipse(
                    (cur_x + 8.5 * scale, py + ph / 2.0 - 3 * scale, cur_x + 14.5 * scale, py + ph / 2.0 + 3 * scale),
                    fill=(*_hex_to_rgb(pill.dot), 255),
                )
                tx = cur_x + 19.0 * scale
            draw.text((tx, py + ph / 2.0), pill.text, font=f_pill, fill=(*_hex_to_rgb(pill.fg), 255), anchor="lm")
            cur_x += pw + 7.0 * scale

    draw.text((30 * scale, 562 * scale), "特征", font=f_pill, fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255), anchor="lm")
    if trait_pills:
        _draw_pil_pills(trait_pills, 551.0)
    else:
        draw.text((68 * scale, 562 * scale), "能力分布均衡，暂无显著强弱项", font=f_pill, fill=(*_hex_to_rgb(COLOR_TEXT_SECONDARY), 255), anchor="lm")

    draw.text((30 * scale, 595 * scale), "Tag", font=f_pill, fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255), anchor="lm")
    if tag_pills:
        _draw_pil_pills(tag_pills, 584.0)
    elif fallback_note:
        draw.text((68 * scale, 595 * scale), fallback_note, font=f_pill, fill=(*_hex_to_rgb(COLOR_TEXT_MUTED), 255), anchor="lm")

    final_img = Image.alpha_composite(img, overlay).resize(
        (CANVAS_WIDTH, CANVAS_HEIGHT), Image.Resampling.LANCZOS
    )
    buf = io.BytesIO()
    final_img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _render_png_with_cairosvg(report: TalentTreeReport) -> bytes | None:
    """Fallback PNG conversion via `cairosvg` if installed."""
    try:
        import cairosvg
    except ImportError:
        return None
    svg_bytes = render_talent_radar_svg(report).encode("utf-8")
    return cairosvg.svg2png(bytestring=svg_bytes, scale=2.0)


def render_talent_radar_png(
    report: TalentTreeReport,
    *,
    font_path: str | None = None,
) -> bytes | None:
    """Render the talent tree radar chart as PNG bytes if Pillow/cairosvg and a CJK font exist.

    Returns `None` cleanly when no CJK font or PNG backend is available so callers can
    fall back to crisp vector SVG without tofu squares.
    """
    if _discover_cjk_font_path(font_path) is None:
        return None
    png = _render_png_with_pillow(report, font_path=font_path)
    if png is not None:
        return png
    return _render_png_with_cairosvg(report)


def render_talent_radar(
    report: TalentTreeReport,
    *,
    font_path: str | None = None,
) -> tuple[bytes, str]:
    """Render radar chart returning `(image_bytes, mime_type)`.

    Prefers `"image/png"` when Pillow or cairosvg AND a CJK font are available;
    otherwise falls back cleanly to UTF-8 encoded `"image/svg+xml"`.
    """
    png = render_talent_radar_png(report, font_path=font_path)
    if png:
        return png, "image/png"
    svg = render_talent_radar_svg(report)
    return svg.encode("utf-8"), "image/svg+xml"


__all__ = [
    "clear_font_cache",
    "render_radar_svg_fragment",
    "render_talent_radar",
    "render_talent_radar_png",
    "render_talent_radar_svg",
]
