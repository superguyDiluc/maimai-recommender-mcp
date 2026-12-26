"""Single-chart deep-fit diagnostic share card builder (1120 x 480)."""

from __future__ import annotations

from maimai_recommender_mcp.schema import ChartFitReport, PlayerSnapshot
from maimai_recommender_mcp.viz.components import (
    PillItem,
    clamp_finite,
    esc,
    render_canvas_shell,
    render_footer,
    render_jacket_art,
    render_panel,
    render_pill,
    render_pill_wrap,
    safe_finite,
    safe_svg_id,
    svg_close,
    svg_open,
    truncate_visual,
    wrap_visual_lines,
)
from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    CardTheme,
    achievement_to_rank,
    difficulty_style,
    rank_style,
    tone_style,
)

CANVAS_WIDTH = 1120
CANVAS_HEIGHT = 480

_DIM_SHORT_NAMES = {
    "tap": "点击底力",
    "slide": "星星滑键",
    "hold_touch": "长条触控",
    "break": "绝赞密度",
    "notes": "耐力物量",
    "stamina": "耐力物量",
    "speed": "高速爆发",
    "bpm_fast": "高速爆发",
    "bpm_slow_mid": "低中速控准",
}


def _render_three_point_scale(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    ds: float,
    fit_diff: float | None,
    personal_diff: float,
    inflate_bonus: float,
    personal_dividend: float,
    theme: CardTheme,
) -> str:
    """Render visual 3-point difficulty scale (Official DS vs Fit vs Personal)."""
    vals = [ds, personal_diff]
    if fit_diff is not None:
        vals.append(fit_diff)
    lo = min(vals) - 0.35
    hi = max(vals) + 0.35
    if hi - lo < 0.8:
        mid = (lo + hi) / 2.0
        lo, hi = mid - 0.45, mid + 0.45
    span = max(0.01, hi - lo)

    track_x = x + 28.0
    track_w = width - 210.0
    track_y = y + 48.0

    def _px(v: float) -> float:
        return track_x + clamp_finite((v - lo) / span, 0.0, 1.0) * track_w

    parts: list[str] = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="14" fill="#f5fbff" stroke="{theme.card_border}" stroke-width="1.2"/>',
        f'<text x="{x + 18:.1f}" y="{y + 21:.1f}" fill="{theme.text_primary}" '
        'font-size="12" font-weight="800">三维定数对比尺</text>',
        f'<text x="{track_x + track_w:.1f}" y="{y + 21:.1f}" text-anchor="end" '
        f'fill="{theme.text_muted}" font-size="10.2" font-weight="600">左低(更易)  ←  →  右高(更难)</text>',
        # Track background & subtle ticks.
        f'<rect x="{track_x:.1f}" y="{track_y:.1f}" width="{track_w:.1f}" height="8" rx="4" fill="#dbeafe"/>',
    ]

    for tick_frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        tx = track_x + tick_frac * track_w
        tv = lo + tick_frac * span
        parts.append(
            f'<line x1="{tx:.1f}" y1="{track_y - 3:.1f}" x2="{tx:.1f}" y2="{track_y + 11:.1f}" '
            f'stroke="{theme.card_border}" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{tx:.1f}" y="{track_y + 25:.1f}" text-anchor="middle" '
            f'fill="{theme.text_faint}" font-size="9.5" font-weight="600">{tv:.2f}</text>'
        )

    # Personal dividend highlight connector from ds -> personal_diff.
    x_ds = _px(ds)
    x_pers = _px(personal_diff)
    pers_col = (
        theme.positive
        if personal_dividend >= 0.05
        else (theme.negative if personal_dividend <= -0.05 else theme.brand_primary)
    )
    span_x0, span_x1 = min(x_ds, x_pers), max(x_ds, x_pers)
    if span_x1 - span_x0 > 2.0:
        parts.append(
            f'<rect x="{span_x0:.1f}" y="{track_y:.1f}" width="{span_x1 - span_x0:.1f}" height="8" '
            f'rx="4" fill="{pers_col}" fill-opacity="0.72"/>'
        )

    # Collect markers sorted by x so close markers stagger cleanly (no overlap!).
    markers: list[tuple[float, str, str, str]] = [
        (x_ds, f"DS {ds:.1f}", "#475569", "官方"),
        (x_pers, f"体 {personal_diff:.2f}", pers_col, "体感"),
    ]
    if fit_diff is not None:
        markers.append((_px(fit_diff), f"拟 {fit_diff:.2f}", theme.brand_primary, "拟合"))
    markers.sort(key=lambda m: m[0])

    # Place labels alternately above the track at staggered y offsets when close.
    last_label_x = -999.0
    above_row = 0
    for mx, mlabel, mcol, _ in markers:
        if mx - last_label_x < 64.0:
            above_row = 1 - above_row
        else:
            above_row = 0
        ly = track_y - 12.0 if above_row == 0 else track_y - 26.0
        parts.extend(
            [
                f'<line x1="{mx:.1f}" y1="{ly + 3:.1f}" x2="{mx:.1f}" y2="{track_y + 4:.1f}" '
                f'stroke="{mcol}" stroke-width="1.3" stroke-dasharray="2 2"/>',
                f'<circle cx="{mx:.1f}" cy="{track_y + 4:.1f}" r="6.5" fill="{mcol}" stroke="#ffffff" stroke-width="2.2"/>',
                f'<text x="{mx:.1f}" y="{ly:.1f}" text-anchor="middle" fill="{mcol}" '
                f'font-size="10.2" font-weight="800">{esc(mlabel)}</text>',
            ]
        )
        last_label_x = mx

    # Right-side dividend summary block.
    rx = x + width - 166.0
    parts.append(
        f'<line x1="{rx - 10:.1f}" y1="{y + 12:.1f}" x2="{rx - 10:.1f}" y2="{y + height - 12:.1f}" '
        f'stroke="{theme.card_divider}" stroke-width="1.2"/>'
    )
    inf_col = theme.positive_text if inflate_bonus >= 0.05 else (theme.negative_text if inflate_bonus <= -0.05 else theme.text_secondary)
    div_col = theme.positive_text if personal_dividend >= 0.05 else (theme.negative_text if personal_dividend <= -0.05 else theme.text_secondary)
    parts.extend(
        [
            f'<text x="{rx:.1f}" y="{y + 27:.1f}" fill="{theme.text_muted}" font-size="10.2" font-weight="700">大众虚高红利</text>',
            f'<text x="{x + width - 16:.1f}" y="{y + 30:.1f}" text-anchor="end" fill="{inf_col}" '
            f'font-size="15.0" font-weight="900">{inflate_bonus:+.2f}</text>',
            f'<text x="{rx:.1f}" y="{y + 57:.1f}" fill="{theme.text_muted}" font-size="10.2" font-weight="700">个人总红利</text>',
            f'<text x="{x + width - 16:.1f}" y="{y + 62:.1f}" text-anchor="end" fill="{div_col}" '
            f'font-size="21.0" font-weight="900">{personal_dividend:+.2f}</text>',
            f'<text x="{x + width - 16:.1f}" y="{y + 78:.1f}" text-anchor="end" fill="{theme.text_faint}" '
            'font-size="9.0" font-weight="600">正值绿 = 吃分更易</text>',
        ]
    )
    return "\n".join(parts)


def _verdict_tone(verdict: str, fallback: str) -> str:
    """Derive bottom verdict banner tone from ``ChartFitReport.verdict`` text."""
    text = verdict.strip()
    if "强力推荐" in text or "推荐上分" in text:
        return "green"
    if "谨慎避坑" in text:
        return "rose"
    if "已达成" in text:
        return "violet"
    if "暂无净涨分" in text:
        return "amber"
    if "中性可选" in text:
        return "blue"
    return fallback


def build_chart_fit_card_svg(
    report: ChartFitReport,
    *,
    snapshot: PlayerSnapshot | None = None,
    cover_href: str | None = None,
    font_family: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> tuple[str, int, int]:
    """Build ``1120 x 480`` shareable single-chart deep-fit diagnostic card."""
    w, h = CANVAS_WIDTH, CANVAS_HEIGHT
    chart = report.chart
    dstyle = difficulty_style(chart.level_index, theme)

    div = safe_finite(report.personal_dividend) or 0.0
    inf_b = safe_finite(report.inflate_bonus) or 0.0
    fit_v = safe_finite(report.fit_diff)
    pers_v = safe_finite(report.personal_diff) or report.ds

    # Align top-right badge thresholds with TalentTreeEngine.explain_chart_fit().
    if div >= 0.35:
        badge_txt, badge_tone = f"强烈吃分 {div:+.2f}", "green"
    elif div >= 0.15:
        badge_txt, badge_tone = f"推荐吃分 {div:+.2f}", "green"
    elif div <= -0.25:
        badge_txt, badge_tone = f"谨慎避坑 {div:+.2f}", "rose"
    elif div <= -0.05:
        badge_txt, badge_tone = f"略微偏难 {div:+.2f}", "amber"
    else:
        badge_txt, badge_tone = f"标准拟合 {div:+.2f}", "blue"

    parts: list[str] = [
        svg_open(
            w,
            h,
            aria_label=f"Chart Fit Card - {chart.title}",
            font_family=font_family,
            theme=theme,
        ),
        render_canvas_shell(
            w,
            h,
            theme=theme,
            font_family=font_family,
            rating_for_plate=(snapshot.total_rating if snapshot else 0),
            accent_glow=dstyle.accent,
        ),
        render_panel(24.0, 20.0, w - 48.0, 414.0, rx=22.0, shadow=True, theme=theme),
        # Difficulty accent strip across top of hero card.
        f'<rect x="52" y="20.5" width="{w - 104}" height="4" rx="2" fill="{dstyle.accent}"/>',
    ]

    # Left 300x300 hero jacket + compact metadata pills below.
    jx, jy, jsize = 48.0, 44.0, 300.0
    parts.append(
        render_jacket_art(
            jx,
            jy,
            jsize,
            title=chart.title,
            chart_type=chart.chart_type,
            level_index=chart.level_index,
            pool=report.pool,
            ds=report.ds,
            cover_href=cover_href,
            corner_bottom_left=(f"{dstyle.short_name} {report.ds:.1f}" if cover_href else ""),
            corner_bottom_right="IN B50" if report.in_b50 else "",
            rx=20.0,
            clip_id=safe_svg_id(f"fit-{chart.chart_uid}", prefix="fit"),
            theme=theme,
        )
    )

    # Below-jacket meta pills (BPM / Notes / Break / Player Current).
    meta_pills: list[PillItem] = []
    if chart.bpm is not None and chart.bpm > 0:
        meta_pills.append(PillItem(f"BPM {chart.bpm:g}", "#f8fafc", "#cbd5e1", "#334155"))
    if chart.notes.total_notes > 0:
        meta_pills.append(PillItem(f"物量 {chart.notes.total_notes}", "#f8fafc", "#cbd5e1", "#334155"))
    if chart.notes.break_ > 0:
        meta_pills.append(PillItem(f"绝赞 {chart.notes.break_}", theme.warning_bg, theme.warning_border, theme.warning_text))
    if chart.cnt > 0:
        meta_pills.append(PillItem(f"样本 {chart.cnt:,}", theme.info_bg, theme.info_border, theme.info_text))
    if meta_pills:
        mp_svg, _ = render_pill_wrap(jx, jy + jsize + 14.0, jsize, meta_pills, height=22.0, font_size=10.2, gap_x=6.0, gap_y=6.0, max_rows=2)
        parts.append(mp_svg)

    # Player current line right underneath jacket meta pills.
    cur_y = jy + jsize + 68.0
    if report.current_achievement is not None:
        rlabel = achievement_to_rank(report.current_achievement)
        rstyle = rank_style(rlabel)
        cur_txt = f"当前 {report.current_achievement:.2f}% ({rlabel})"
        if report.current_rating is not None:
            cur_txt += f" · {report.current_rating} 分"
        parts.append(
            f'<text x="{jx + jsize / 2:.1f}" y="{cur_y:.1f}" text-anchor="middle" '
            f'fill="{rstyle.fg}" font-size="11.2" font-weight="800">{esc(cur_txt)}</text>'
        )
    else:
        floor_txt = f"未游玩 · 当前 {report.pool.upper()} 地板 {report.floor_rating} 分"
        parts.append(
            f'<text x="{jx + jsize / 2:.1f}" y="{cur_y:.1f}" text-anchor="middle" '
            f'fill="{theme.text_muted}" font-size="11.0" font-weight="700">{esc(floor_txt)}</text>'
        )

    # Right panel content.
    rx, rw = 376.0, 692.0

    # Title + verdict badge (render once at x=0 to measure exact pill width).
    bts = tone_style(badge_tone, theme)
    _, bw = render_pill(
        0.0,
        46.0,
        badge_txt,
        bg=bts.badge_bg,
        border=bts.border,
        fg=bts.badge_fg,
        height=28.0,
        font_size=11.8,
        dot=bts.accent,
        pad_x=11.0,
        max_width=180.0,
    )
    badge_svg, _ = render_pill(
        rx + rw - bw,
        46.0,
        badge_txt,
        bg=bts.badge_bg,
        border=bts.border,
        fg=bts.badge_fg,
        height=28.0,
        font_size=11.8,
        dot=bts.accent,
        pad_x=11.0,
        max_width=180.0,
    )
    parts.append(badge_svg)

    title_max_units = max(6.0, (rw - bw - 16.0) / 22.5)
    parts.append(
        f'<text x="{rx:.1f}" y="{69.0:.1f}" fill="{theme.text_primary}" '
        f'font-size="22.5" font-weight="900">{esc(truncate_visual(chart.title, title_max_units))}</text>'
    )

    sub_pieces = [dstyle.name, chart.chart_type.upper(), report.pool.upper()]
    if chart.artist:
        sub_pieces.append(chart.artist)
    if chart.version:
        sub_pieces.append(chart.version)
    sub_str = " · ".join(sub_pieces)
    parts.append(
        f'<text x="{rx:.1f}" y="{93.0:.1f}" fill="{theme.text_muted}" '
        f'font-size="12.0" font-weight="600">{esc(truncate_visual(sub_str, rw / 11.8))}</text>'
    )

    # 3-point difficulty scale (slightly tighter top to preserve breathing room below 2-row pills).
    parts.append(
        _render_three_point_scale(
            rx,
            106.0,
            rw,
            86.0,
            ds=report.ds,
            fit_diff=fit_v,
            personal_diff=pers_v,
            inflate_bonus=inf_b,
            personal_dividend=div,
            theme=theme,
        )
    )

    # 7-axis dimension & DXRating tag impact pills (positive = easier/green, negative = harder/rose).
    parts.append(
        f'<text x="{rx:.1f}" y="{210.0:.1f}" fill="{theme.text_secondary}" '
        'font-size="11.5" font-weight="800">维度与社区 Tag 个人影响</text>'
    )
    parts.append(
        f'<text x="{rx + rw:.1f}" y="{210.0:.1f}" text-anchor="end" fill="{theme.text_faint}" '
        'font-size="10.0" font-weight="600">正值绿 = 吃分优势 · 负值红 = 短板逆风</text>'
    )
    impact_pills: list[PillItem] = []
    for k, val in sorted(report.dimension_impacts.items(), key=lambda kv: -abs(kv[1])):
        v = safe_finite(val)
        if v is None:
            continue
        label = _DIM_SHORT_NAMES.get(k, k)
        if v >= 0:
            impact_pills.append(PillItem(f"{label} {v:+.2f}", theme.positive_bg, theme.positive_border, theme.positive_text, theme.positive))
        else:
            impact_pills.append(PillItem(f"{label} {v:+.2f}", theme.negative_bg, theme.negative_border, theme.negative_text, theme.negative))
    for k, val in sorted(report.tag_impacts.items(), key=lambda kv: -abs(kv[1])):
        v = safe_finite(val)
        if v is None:
            continue
        if v >= 0:
            impact_pills.append(PillItem(f"#{k} {v:+.2f}", theme.positive_bg, theme.positive_border, theme.positive_text))
        else:
            impact_pills.append(PillItem(f"#{k} {v:+.2f}", theme.negative_bg, theme.negative_border, theme.negative_text))

    if impact_pills:
        ip_svg, _ = render_pill_wrap(
            rx, 218.0, rw, impact_pills[:10], height=22.0, font_size=10.5, gap_x=6.0, gap_y=5.0, max_rows=2
        )
        parts.append(ip_svg)
    else:
        parts.append(
            f'<text x="{rx:.1f}" y="{236.0:.1f}" fill="{theme.text_muted}" '
            'font-size="11.2" font-weight="600">与个人能力模型基本中性贴合（无显著偏向维度）</text>'
        )

    # Official rating gain cards (baseline y=293 gives generous gap under 2-row pills ending at y=267).
    parts.append(
        f'<text x="{rx:.1f}" y="{293.0:.1f}" fill="{theme.text_secondary}" '
        'font-size="11.5" font-weight="800">官方 DS 净涨分测算</text>'
    )
    gains = list(report.target_gains)[:5]
    gy, gh = 302.0, 56.0
    if gains:
        ggap = 10.0
        gw = (rw - ggap * (len(gains) - 1)) / len(gains)
        for idx, g in enumerate(gains):
            gx = rx + idx * (gw + ggap)
            is_sssp = g.label.upper() == "SSS+"
            if g.gain > 0:
                gbg = theme.violet_bg if is_sssp else theme.positive_bg
                gbd = theme.violet_border if is_sssp else theme.positive_border
                gfg = theme.violet if is_sssp else theme.positive_text
                gval = f"+{g.gain}"
            else:
                gbg, gbd, gfg, gval = "#f1f5f9", "#cbd5e1", "#64748b", "已达"
            parts.extend(
                [
                    f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" '
                    f'rx="11" fill="{gbg}" stroke="{gbd}" stroke-width="1.2"/>',
                    f'<text x="{gx + 10:.1f}" y="{gy + 19:.1f}" fill="{gfg}" '
                    f'font-size="11.5" font-weight="800">{esc(g.label)}</text>',
                    f'<text x="{gx + gw - 10:.1f}" y="{gy + 19:.1f}" text-anchor="end" '
                    f'fill="{theme.text_muted}" font-size="9.6" font-weight="600">{g.achievement:.1f}%</text>',
                    f'<text x="{gx + 10:.1f}" y="{gy + 44:.1f}" fill="{theme.text_secondary}" '
                    f'font-size="10.8" font-weight="700">{g.rating} 分</text>',
                    f'<text x="{gx + gw - 10:.1f}" y="{gy + 46:.1f}" text-anchor="end" '
                    f'fill="{gfg}" font-size="17.5" font-weight="900">{esc(gval)}</text>',
                ]
            )
    else:
        parts.extend(
            [
                f'<rect x="{rx:.1f}" y="{gy:.1f}" width="{rw:.1f}" height="{gh:.1f}" '
                f'rx="11" fill="#f8fafc" stroke="{theme.card_divider}" stroke-width="1.1"/>',
                f'<text x="{rx + rw / 2:.1f}" y="{gy + 33:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="11.5" font-weight="600">暂无目标评级涨分测算</text>',
            ]
        )

    # Verdict banner at bottom of right panel (tone follows report.verdict, not badge threshold).
    vy, vh = 370.0, 48.0
    verdict_raw = report.verdict.strip() or ("；".join(report.reasons[:2]) if report.reasons else "建议结合当前手感与分段目标安排推歌。")
    vts = tone_style(_verdict_tone(verdict_raw, badge_tone), theme)
    vlines = wrap_visual_lines(verdict_raw, (rw - 86.0) / 11.4, max_lines=2)
    parts.extend(
        [
            f'<rect x="{rx:.1f}" y="{vy:.1f}" width="{rw:.1f}" height="{vh:.1f}" '
            f'rx="12" fill="{vts.bg}" stroke="{vts.border}" stroke-width="1.3"/>',
            f'<rect x="{rx:.1f}" y="{vy + 8:.1f}" width="4.5" height="{vh - 16:.1f}" '
            f'rx="2.25" fill="{vts.accent}"/>',
            f'<text x="{rx + 16:.1f}" y="{vy + 29:.1f}" fill="{vts.badge_fg}" '
            'font-size="11.0" font-weight="800">结论</text>',
        ]
    )
    if len(vlines) == 1:
        parts.append(
            f'<text x="{rx + 50:.1f}" y="{vy + 29:.1f}" fill="{vts.text}" '
            f'font-size="11.6" font-weight="700">{esc(vlines[0])}</text>'
        )
    elif vlines:
        parts.append(
            f'<text x="{rx + 50:.1f}" y="{vy + 21:.1f}" fill="{vts.text}" '
            f'font-size="11.1" font-weight="700">{esc(vlines[0])}</text>'
        )
        parts.append(
            f'<text x="{rx + 50:.1f}" y="{vy + 37:.1f}" fill="{vts.text}" '
            f'font-size="11.1" font-weight="700">{esc(vlines[1])}</text>'
        )

    parts.append(render_footer(w, h, theme=theme, extra_text=f"{chart.chart_uid} · 1120×480"))
    parts.append(svg_close())
    return "\n".join(parts), w, h


__all__ = ["CANVAS_HEIGHT", "CANVAS_WIDTH", "build_chart_fit_card_svg"]
