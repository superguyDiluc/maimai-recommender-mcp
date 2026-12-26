"""Talent tree & 7-axis radar showcase poster builder (1440 x 920)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from maimai_recommender_mcp.schema import TalentTreeReport
from maimai_recommender_mcp.viz.components import (
    PillItem,
    esc,
    render_canvas_shell,
    render_diverging_tag_bars,
    render_footer,
    render_jacket_art,
    render_notice_bar,
    render_panel,
    render_pill_wrap,
    render_player_banner,
    safe_finite,
    safe_svg_id,
    svg_close,
    svg_open,
    truncate_visual,
)
from maimai_recommender_mcp.viz.radar import render_radar_svg_fragment
from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    CardTheme,
    achievement_to_rank,
    rank_style,
)

CANVAS_WIDTH = 1440
CANVAS_HEIGHT = 920


def _format_median_rating(value: float) -> str:
    val = safe_finite(value)
    if val is None or val <= 0:
        return "—"
    rounded = round(val, 1)
    return str(int(rounded)) if abs(rounded - round(rounded)) < 0.05 else f"{rounded:.1f}"


def _pick(obj: Any, *names: str, default: Any = None) -> Any:
    """Read field cleanly from either a mapping or an object/Pydantic model."""
    for name in names:
        if isinstance(obj, Mapping):
            if name in obj and obj[name] is not None:
                return obj[name]
        else:
            val = getattr(obj, name, None)
            if val is not None:
                return val
    return default


def _render_rep_mini_card(
    x: float,
    y: float,
    width: float,
    height: float,
    item: Any,
    idx: int,
    covers: Mapping[str, str],
    theme: CardTheme,
) -> str:
    """Render one representative B50 chart mini-card with real jacket."""
    chart_uid = str(_pick(item, "chart_uid", default=f"rep-{idx}"))
    title = str(_pick(item, "title", default=chart_uid))
    chart_type = str(_pick(item, "chart_type", default="dx"))
    level_index = int(_pick(item, "level_index", default=3))
    ds = float(safe_finite(_pick(item, "ds", default=0.0)) or 0.0)
    fit_diff = safe_finite(_pick(item, "fit_diff"))
    is_new = bool(_pick(item, "is_new", "is_b15", default=False))
    pool = str(_pick(item, "pool", default=("b15" if is_new else "b35")))
    acc = safe_finite(_pick(item, "achievement", "current_achievement"))
    rating = _pick(item, "rating", "official_rating", "current_rating")
    cover_href = _pick(item, "cover_href") or covers.get(chart_uid)

    parts: list[str] = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="13" fill="#f8fcff" stroke="{theme.card_border}" stroke-width="1.2"/>',
        render_jacket_art(
            x + 10.0,
            y + 10.0,
            82.0,
            title=title,
            chart_type=chart_type,
            level_index=level_index,
            pool=pool,
            ds=ds,
            cover_href=cover_href,
            corner_bottom_left=f"#{idx + 1}",
            rx=10.0,
            clip_id=safe_svg_id(f"rep-{idx}-{chart_uid}", prefix="rep"),
            theme=theme,
        ),
    ]

    # Right compact stats beside jacket.
    sx = x + 102.0
    sw = width - 112.0
    if acc is not None:
        rlabel = achievement_to_rank(acc)
        rstyle = rank_style(rlabel)
        parts.extend(
            [
                f'<rect x="{sx:.1f}" y="{y + 12:.1f}" width="{min(56.0, sw):.1f}" height="20" '
                f'rx="10" fill="{rstyle.bg}" stroke="{rstyle.border}" stroke-width="1.1"/>',
                f'<text x="{sx + min(56.0, sw) / 2:.1f}" y="{y + 25.5:.1f}" text-anchor="middle" '
                f'fill="{rstyle.fg}" font-size="10.5" font-weight="800">{esc(rlabel)}</text>',
                f'<text x="{sx:.1f}" y="{y + 50:.1f}" fill="{theme.text_primary}" '
                f'font-size="12.5" font-weight="800">{acc:.2f}%</text>',
            ]
        )
    else:
        parts.append(
            f'<text x="{sx:.1f}" y="{y + 34:.1f}" fill="{theme.text_muted}" '
            f'font-size="10.5" font-weight="700">代表曲 #{idx + 1}</text>'
        )

    if rating is not None:
        parts.append(
            f'<text x="{sx:.1f}" y="{y + 69:.1f}" fill="{theme.brand_primary}" '
            f'font-size="12.0" font-weight="800">{max(0, int(rating))} 分</text>'
        )

    ds_line = f"DS {ds:.1f}" if fit_diff is None else f"DS {ds:.1f} · 拟 {fit_diff:.1f}"
    parts.append(
        f'<text x="{sx:.1f}" y="{y + 88:.1f}" fill="{theme.text_muted}" '
        f'font-size="9.5" font-weight="600">{esc(truncate_visual(ds_line, sw / 9.2))}</text>'
    )

    # Bottom title band across full card width.
    parts.append(
        f'<text x="{x + 11:.1f}" y="{y + 116:.1f}" fill="{theme.text_primary}" '
        f'font-size="12.0" font-weight="800">{esc(truncate_visual(title, (width - 22) / 11.8))}</text>'
    )
    parts.append(
        f'<text x="{x + 11:.1f}" y="{y + 134:.1f}" fill="{theme.text_muted}" '
        f'font-size="9.6" font-weight="600">{esc(truncate_visual(chart_uid, (width - 22) / 9.2))}</text>'
    )
    return "\n".join(parts)


def build_talent_card_svg(
    report: TalentTreeReport,
    *,
    is_full_records: bool = False,
    representative_charts: Sequence[Any] = (),
    covers: Mapping[str, str] | None = None,
    display_name: str | None = None,
    font_family: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> tuple[str, int, int]:
    """Build the ``1440 x 920`` landscape talent tree & radar poster SVG."""
    w, h = CANVAS_WIDTH, CANVAS_HEIGHT
    cover_map = covers or {}
    dim_count = len(report.dimensions)

    subtitle_parts: list[str] = []
    if report.sample_scores_count > 0:
        subtitle_parts.append(f"分析样本 {report.sample_scores_count} 谱")
    if report.b35_count or report.b15_count:
        subtitle_parts.append(f"B35 {report.b35_count}/35 · B15 {report.b15_count}/15")
    else:
        subtitle_parts.append(f"{dim_count} 维共有属性画像")
    subtitle_parts.append("personal_diff = fit_diff - bias")

    mode_pill = "全量成绩诊断" if is_full_records else "B50 优势牵引"
    mode_tone = "green" if is_full_records else "amber"

    right_title = "分析维度 / 样本"
    right_val = f"{dim_count} 维 · {report.sample_scores_count} 谱"
    top15 = safe_finite(report.top15_avg_ds)
    right_sub = f"Top15 均定数 {top15:.2f}" if (top15 is not None and top15 > 0) else "拟合定数偏移模型"

    parts: list[str] = [
        svg_open(
            w,
            h,
            aria_label=f"Talent Tree Poster - {report.account_key}",
            font_family=font_family,
            theme=theme,
        ),
        render_canvas_shell(
            w,
            h,
            theme=theme,
            font_family=font_family,
            rating_for_plate=report.total_rating,
        ),
        render_player_banner(
            32.0,
            24.0,
            w - 64.0,
            account_key=(display_name or report.account_key or "Player"),
            total_rating=report.total_rating,
            b35_rating=report.b35_rating,
            b35_floor=report.b35_floor,
            b15_rating=report.b15_rating,
            b15_floor=report.b15_floor,
            b35_empty_slots=report.b35_empty_slots,
            b15_empty_slots=report.b15_empty_slots,
            subtitle=" · ".join(subtitle_parts),
            right_badge_title=right_title,
            right_badge_value=right_val,
            right_badge_sub=right_sub,
            mode_pill=mode_pill,
            mode_tone=mode_tone,
            eyebrow=f"maimai DX · 个人天赋树 {dim_count} 维能力海报",
            theme=theme,
        ),
    ]

    # TOP-PINNED F-07 disclaimer / archive notice (always at y=140, well below banner and < 220).
    if not is_full_records:
        notice_text = "当前仅基于公开 B50（50 首最佳成绩）分析，以优势牵引为主；完整短板诊断与 B50 外补分需同步全量成绩。"
        if report.slot_fill_notice:
            notice_text = f"{notice_text}  |  {report.slot_fill_notice}"
        parts.append(
            render_notice_bar(
                32.0,
                140.0,
                w - 64.0,
                notice_text,
                tone="amber",
                badge="B50 局限提示",
                height=38.0,
                icon="warn",
                theme=theme,
            )
        )
    elif report.slot_fill_notice:
        parts.append(
            render_notice_bar(
                32.0,
                140.0,
                w - 64.0,
                report.slot_fill_notice,
                tone="blue",
                badge="空槽补分提示",
                height=38.0,
                icon="info",
                theme=theme,
            )
        )
    else:
        avg_fit = safe_finite(report.avg_fit_diff)
        fit_seg = f" · 均拟合 {avg_fit:.2f}" if avg_fit is not None else ""
        b35_med_str = _format_median_rating(report.b35_median)
        b15_med_str = _format_median_rating(report.b15_median)
        parts.append(
            render_notice_bar(
                32.0,
                140.0,
                w - 64.0,
                f"已基于全量成绩档案建立能力画像（B35 中位单曲分 {b35_med_str} · B15 中位单曲分 {b15_med_str}{fit_seg}）",
                tone="green",
                badge="全量档案",
                height=38.0,
                icon="check",
                theme=theme,
            )
        )

    # Left panel (~51%): 7-axis circle radar + 4 KPI cards.
    lx, ly, lw, lh = 32.0, 196.0, 700.0, 672.0
    parts.extend(
        [
            render_panel(lx, ly, lw, lh, rx=20.0, shadow=True, theme=theme),
            f'<rect x="{lx + 22:.1f}" y="{ly + 20:.1f}" width="4.5" height="20" rx="2.25" fill="url(#brand-grad)"/>',
            f'<text x="{lx + 34:.1f}" y="{ly + 36:.1f}" fill="{theme.text_primary}" '
            f'font-size="16.5" font-weight="800">{dim_count} 维能力雷达图</text>',
            # Mini legend top-right of radar panel.
            f'<circle cx="{lx + lw - 216:.1f}" cy="{ly + 30:.1f}" r="4" fill="{theme.positive}"/>',
            f'<text x="{lx + lw - 207:.1f}" y="{ly + 34:.1f}" fill="{theme.text_secondary}" '
            'font-size="11" font-weight="700">强项 (-)</text>',
            f'<circle cx="{lx + lw - 146:.1f}" cy="{ly + 30:.1f}" r="4" fill="{theme.negative}"/>',
            f'<text x="{lx + lw - 137:.1f}" y="{ly + 34:.1f}" fill="{theme.text_secondary}" '
            'font-size="11" font-weight="700">短板 (+)</text>',
            f'<line x1="{lx + lw - 78:.1f}" y1="{ly + 30:.1f}" x2="{lx + lw - 58:.1f}" y2="{ly + 30:.1f}" '
            f'stroke="{theme.radar_baseline}" stroke-width="2" stroke-dasharray="4 3"/>',
            f'<text x="{lx + lw - 53:.1f}" y="{ly + 34:.1f}" fill="{theme.text_secondary}" '
            'font-size="11" font-weight="700">50 基准</text>',
            f'<line x1="{lx + 22:.1f}" y1="{ly + 52:.1f}" x2="{lx + lw - 22:.1f}" y2="{ly + 52:.1f}" '
            f'stroke="{theme.card_divider}" stroke-width="1.2"/>',
            render_radar_svg_fragment(
                report,
                cx=lx + lw / 2.0,
                cy=ly + 314.0,
                radius=178.0,
                theme="circle",
                font_family=font_family,
                id_prefix="talent-radar",
            ),
        ]
    )

    # Bottom KPI strip inside left panel.
    avg_fit = safe_finite(report.avg_fit_diff)
    kpis = [
        ("B35 中位单曲分", _format_median_rating(report.b35_median), theme.b35_accent),
        ("B15 中位单曲分", _format_median_rating(report.b15_median), theme.b15_accent),
        ("Top15 均定数", f"{top15:.2f}" if (top15 is not None and top15 > 0) else "—", theme.positive),
        ("均拟合定数", f"{avg_fit:.2f}" if (avg_fit is not None and avg_fit > 0) else "—", theme.warning),
    ]
    kpi_gap = 12.0
    kpi_w = (lw - 44.0 - kpi_gap * 3.0) / 4.0
    kpi_y = ly + lh - 92.0
    for idx, (k_label, k_val, k_col) in enumerate(kpis):
        kx = lx + 22.0 + idx * (kpi_w + kpi_gap)
        parts.extend(
            [
                f'<rect x="{kx:.1f}" y="{kpi_y:.1f}" width="{kpi_w:.1f}" height="68" '
                f'rx="12" fill="#f8fcff" stroke="{theme.card_border}" stroke-width="1.1"/>',
                f'<rect x="{kx + 12:.1f}" y="{kpi_y:.1f}" width="{kpi_w - 24:.1f}" height="3" '
                f'rx="1.5" fill="{k_col}"/>',
                f'<text x="{kx + kpi_w / 2:.1f}" y="{kpi_y + 26:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="10.8" font-weight="700">{esc(k_label)}</text>',
                f'<text x="{kx + kpi_w / 2:.1f}" y="{kpi_y + 54:.1f}" text-anchor="middle" '
                f'fill="{theme.text_primary}" font-size="21" font-weight="800">{esc(k_val)}</text>',
            ]
        )

    # Right panel (~49%): 3 stacked cards.
    rx, rw = 750.0, 658.0

    # Card 1: Strengths & Weaknesses pill wall.
    c1_y, c1_h = 196.0, 144.0
    parts.extend(
        [
            render_panel(rx, c1_y, rw, c1_h, rx=18.0, shadow=True, theme=theme),
            f'<rect x="{rx + 20:.1f}" y="{c1_y + 18:.1f}" width="4.5" height="18" rx="2.25" fill="{theme.positive}"/>',
            f'<text x="{rx + 32:.1f}" y="{c1_y + 32.5:.1f}" fill="{theme.text_primary}" '
            'font-size="15.5" font-weight="800">核心强弱项画像</text>',
            f'<text x="{rx + rw - 20:.1f}" y="{c1_y + 31.5:.1f}" text-anchor="end" '
            f'fill="{theme.text_muted}" font-size="11" font-weight="600">绿 = 体感偏易吃分 · 红 = 避坑突破</text>',
            f'<text x="{rx + 22:.1f}" y="{c1_y + 68:.1f}" fill="{theme.positive_text}" '
            'font-size="12" font-weight="800">强项</text>',
            f'<text x="{rx + 22:.1f}" y="{c1_y + 109:.1f}" fill="{theme.negative_text}" '
            'font-size="12" font-weight="800">短板</text>',
        ]
    )
    str_pills = [
        PillItem(
            text=truncate_visual(item, 11.0),
            bg=theme.positive_bg,
            border=theme.positive_border,
            fg=theme.positive_text,
            dot=theme.positive,
        )
        for item in report.strengths[:6]
        if str(item).strip()
    ]
    weak_pills = [
        PillItem(
            text=truncate_visual(item, 11.0),
            bg=theme.negative_bg,
            border=theme.negative_border,
            fg=theme.negative_text,
            dot=theme.negative,
        )
        for item in report.weaknesses[:6]
        if str(item).strip()
    ]
    if str_pills:
        s_svg, _ = render_pill_wrap(
            rx + 64.0, c1_y + 51.0, rw - 86.0, str_pills, height=25.0, font_size=11.5, max_rows=1
        )
        parts.append(s_svg)
    else:
        parts.append(
            f'<text x="{rx + 64:.1f}" y="{c1_y + 68:.1f}" fill="{theme.text_muted}" '
            'font-size="11.5" font-weight="600">暂无突出强项（样本均衡）</text>'
        )
    if weak_pills:
        w_svg, _ = render_pill_wrap(
            rx + 64.0, c1_y + 92.0, rw - 86.0, weak_pills, height=25.0, font_size=11.5, max_rows=1
        )
        parts.append(w_svg)
    else:
        parts.append(
            f'<text x="{rx + 64:.1f}" y="{c1_y + 109:.1f}" fill="{theme.text_muted}" '
            'font-size="11.5" font-weight="600">暂无明显短板（或需同步全量成绩深度诊断）</text>'
        )

    # Card 2: DXRating community tag diverging bars.
    c2_y, c2_h = 354.0, 286.0
    bar_svg, _ = render_diverging_tag_bars(
        rx + 20.0,
        c2_y + 50.0,
        rw - 40.0,
        report.tag_biases,
        tag_samples=report.tag_samples,
        max_items=6,
        row_height=31.0,
        theme=theme,
    )
    parts.extend(
        [
            render_panel(rx, c2_y, rw, c2_h, rx=18.0, shadow=True, theme=theme),
            f'<rect x="{rx + 20:.1f}" y="{c2_y + 18:.1f}" width="4.5" height="18" rx="2.25" fill="url(#b15-grad)"/>',
            f'<text x="{rx + 32:.1f}" y="{c2_y + 32.5:.1f}" fill="{theme.text_primary}" '
            'font-size="15.5" font-weight="800">DXRating 社区 Tag 偏移</text>',
            f'<text x="{rx + rw - 20:.1f}" y="{c2_y + 31.5:.1f}" text-anchor="end" '
            f'fill="{theme.text_muted}" font-size="11" font-weight="600">居中 0.00 基准双向条形图</text>',
            bar_svg,
        ]
    )

    # Card 3: Top 3 Representative B50 Charts.
    c3_y, c3_h = 654.0, 214.0
    parts.extend(
        [
            render_panel(rx, c3_y, rw, c3_h, rx=18.0, shadow=True, theme=theme),
            f'<rect x="{rx + 20:.1f}" y="{c3_y + 18:.1f}" width="4.5" height="18" rx="2.25" fill="{theme.warning}"/>',
            f'<text x="{rx + 32:.1f}" y="{c3_y + 32.5:.1f}" fill="{theme.text_primary}" '
            'font-size="15.5" font-weight="800">Top 3 个人代表 B50 曲目</text>',
            f'<text x="{rx + rw - 20:.1f}" y="{c3_y + 31.5:.1f}" text-anchor="end" '
            f'fill="{theme.text_muted}" font-size="11" font-weight="600">按官方单曲 Rating 排序</text>',
        ]
    )
    reps = list(representative_charts)[:3]
    if reps:
        rc_gap = 12.0
        rc_w = (rw - 36.0 - rc_gap * 2.0) / 3.0
        rc_h = 148.0
        for idx, item in enumerate(reps):
            rc_x = rx + 18.0 + idx * (rc_w + rc_gap)
            parts.append(
                _render_rep_mini_card(rc_x, c3_y + 50.0, rc_w, rc_h, item, idx, cover_map, theme)
            )
    else:
        parts.extend(
            [
                f'<rect x="{rx + 18:.1f}" y="{c3_y + 52:.1f}" width="{rw - 36:.1f}" height="142" '
                f'rx="13" fill="#f8fcff" stroke="{theme.card_divider}" stroke-width="1.2" stroke-dasharray="5 4"/>',
                f'<text x="{rx + rw / 2:.1f}" y="{c3_y + 116:.1f}" text-anchor="middle" '
                f'fill="{theme.text_secondary}" font-size="13.5" font-weight="700">暂无可展示的代表 B50 曲目</text>',
                f'<text x="{rx + rw / 2:.1f}" y="{c3_y + 140:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="11">同步玩家成绩后自动嵌入最高分代表曲曲绘</text>',
            ]
        )

    parts.append(render_footer(w, h, theme=theme, extra_text="天赋树海报 · 1440×920"))
    parts.append(svg_close())
    return "\n".join(parts), w, h


__all__ = ["CANVAS_HEIGHT", "CANVAS_WIDTH", "build_talent_card_svg"]
