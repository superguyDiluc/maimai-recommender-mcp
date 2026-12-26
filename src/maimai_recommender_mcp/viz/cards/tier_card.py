"""0.1 DS tier recommendation poster builder (1600 x dynamic, 5-column grid)."""

from __future__ import annotations

from collections.abc import Mapping

from maimai_recommender_mcp.schema import (
    TierChartRecommendation,
    TierRecommendationReport,
)
from maimai_recommender_mcp.viz.components import (
    MetricChip,
    esc,
    render_canvas_shell,
    render_footer,
    render_notice_bar,
    render_panel,
    render_pill,
    render_progress_bar,
    render_song_card,
    safe_finite,
    safe_svg_id,
    svg_close,
    svg_open,
    truncate_visual,
    visual_units,
)
from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    CardTheme,
    rating_tier_style,
    role_style,
)

CANVAS_WIDTH = 1600
MARGIN_X = 32.0
COLS = 5
CARD_W = 296.0
CARD_H = 132.0
COL_GAP = 14.0
ROW_GAP = 14.0
TIER_HEADER_H = 42.0
TIER_GAP = 22.0

_FOCUS_LABELS = {
    "all": "综合推歌",
    "patch": "补分优先",
    "anti_weakness": "短板突破",
    "stretch": "越级冲刺",
}
_AGGR_LABELS = {
    "conservative": "稳健",
    "balanced": "均衡",
    "aggressive": "激进",
}
_ROLE_DEFAULT_LABELS = {
    "safe": "稳妥吃分档",
    "core": "主力涨分档",
    "stretch": "小越级冲刺档",
}


def _pick_gain_chips(rec: TierChartRecommendation, theme: CardTheme) -> list[MetricChip]:
    """Select up to 2 crisp official-`ds` Rating gain chips (prioritizing SSS & SSS+)."""
    gains = list(rec.target_gains)
    if not gains:
        return []
    by_label = {g.label.upper(): g for g in gains}
    chosen = []
    for preferred in ("SSS", "SSS+", "SS+", "SS", "S+"):
        if preferred in by_label:
            chosen.append(by_label[preferred])
        if len(chosen) >= 2:
            break
    if len(chosen) < 2:
        for g in gains:
            if g not in chosen:
                chosen.append(g)
            if len(chosen) >= 2:
                break
    # Order lower rank left, higher rank right.
    chosen.sort(key=lambda g: g.achievement)
    chips: list[MetricChip] = []
    for g in chosen[:2]:
        is_sssp = g.label.upper() == "SSS+"
        if g.gain > 0:
            if is_sssp:
                chips.append(
                    MetricChip(
                        label=f"{g.label} 目标",
                        value=f"+{g.gain}",
                        bg=theme.violet_bg,
                        border=theme.violet_border,
                        label_fg=theme.violet_text,
                        value_fg=theme.violet,
                    )
                )
            else:
                chips.append(
                    MetricChip(
                        label=f"{g.label} 目标",
                        value=f"+{g.gain}",
                        bg=theme.positive_bg,
                        border=theme.positive_border,
                        label_fg=theme.positive_text,
                        value_fg=theme.positive,
                    )
                )
        else:
            chips.append(
                MetricChip(
                    label=f"{g.label}",
                    value="已达",
                    bg="#f1f5f9",
                    border="#cbd5e1",
                    label_fg="#64748b",
                    value_fg="#475569",
                )
            )
    return chips


def _build_footer_tag(rec: TierChartRecommendation) -> tuple[str, str]:
    div = safe_finite(rec.personal_dividend) or 0.0
    if rec.matched_strengths:
        s = "、".join(rec.matched_strengths[:2])
        if div >= 0.05:
            return f"强项 {s} · 红利 {div:+.2f}", "green"
        return f"命中强项：{s}", "green"
    if rec.matched_weaknesses:
        w = "、".join(rec.matched_weaknesses[:2])
        return f"注意短板：{w}", "rose"
    if rec.peer_freq is not None and rec.peer_freq > 0:
        return f"同分段频度 {rec.peer_freq * 100:.0f}%", "blue"
    if div >= 0.08:
        return f"个人吃分红利 {div:+.2f}", "green"
    if div <= -0.08:
        return f"个人体感偏难 {div:+.2f}", "rose"
    if rec.tags:
        return f"Tag: {' · '.join(rec.tags[:2])}", "blue"
    return f"定数红利 {div:+.2f}", "muted"


def _render_milestone_card(
    x: float,
    y: float,
    width: float,
    report: TierRecommendationReport,
    theme: CardTheme,
) -> str:
    """Render step-ladder goal milestone progress bar."""
    h = 72.0
    parts: list[str] = [render_panel(x, y, width, h, rx=16.0, shadow=True, theme=theme)]

    cur = max(0, int(report.current_rating))
    stage = report.stage_target_rating
    goal = report.goal_rating

    if goal is not None and goal > cur:
        # Step-ladder progress bar with stage node.
        gap = max(1, goal - cur)
        if stage is not None and cur < stage < goal:
            stage_frac = (stage - cur) / gap
            stage_label = f"阶段目标 {stage} (+{stage - cur})"
        else:
            stage_frac = None
            stage_label = ""

        # Bar track on left ~70%, summary chips on right.
        bar_x = x + 26.0
        bar_w = width - 350.0
        bar_y = y + 36.0
        parts.extend(
            [
                f'<text x="{bar_x:.1f}" y="{y + 22:.1f}" fill="{theme.text_primary}" '
                'font-size="12.5" font-weight="800">阶段拆解上分里程碑</text>',
                f'<text x="{bar_x + bar_w:.1f}" y="{y + 22:.1f}" text-anchor="end" '
                f'fill="{theme.brand_primary}" font-size="12" font-weight="800">'
                f'距离终极目标还差 +{goal - cur} 分</text>',
                # Track background.
                f'<rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="10" '
                'rx="5" fill="#e2effb"/>',
            ]
        )
        # Current node at left.
        parts.extend(
            [
                f'<circle cx="{bar_x + 5:.1f}" cy="{bar_y + 5:.1f}" r="7.5" fill="{theme.brand_primary}" stroke="#ffffff" stroke-width="2.2"/>',
                f'<text x="{bar_x:.1f}" y="{y + 62:.1f}" fill="{theme.text_primary}" '
                f'font-size="11" font-weight="800">当前 {cur}</text>',
            ]
        )
        # Stage node in middle if present.
        if stage_frac is not None:
            sx = bar_x + max(60.0, min(bar_w - 60.0, bar_w * stage_frac))
            parts.extend(
                [
                    f'<rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{sx - bar_x:.1f}" height="10" '
                    f'rx="5" fill="url(#brand-grad)" fill-opacity="0.55"/>',
                    f'<circle cx="{sx:.1f}" cy="{bar_y + 5:.1f}" r="7.5" fill="{theme.warning}" stroke="#ffffff" stroke-width="2.2"/>',
                    f'<text x="{sx:.1f}" y="{y + 62:.1f}" text-anchor="middle" fill="{theme.warning_text}" '
                    f'font-size="11" font-weight="800">{esc(stage_label)}</text>',
                ]
            )
        # Goal node at right.
        parts.extend(
            [
                f'<circle cx="{bar_x + bar_w - 5:.1f}" cy="{bar_y + 5:.1f}" r="8" fill="{theme.violet}" stroke="#ffffff" stroke-width="2.2"/>',
                f'<text x="{bar_x + bar_w:.1f}" y="{y + 62:.1f}" text-anchor="end" fill="{theme.violet_text}" '
                f'font-size="11" font-weight="800">终极目标 {goal}</text>',
            ]
        )
    else:
        # No future goal -> show pool coverage bar cleanly.
        filled = max(0, (35 - report.b35_empty_slots) + (15 - report.b15_empty_slots))
        bar_x = x + 26.0
        bar_w = width - 350.0
        parts.append(
            render_progress_bar(
                bar_x,
                y + 18.0,
                bar_w,
                10.0,
                filled / 50.0,
                fill_start=theme.brand_primary,
                fill_end=theme.positive,
                grad_id="tier-pool-prog",
                label_left=f"推荐定数区间：{report.ds_min:.1f} – {report.ds_max:.1f}",
                label_right=f"B50 已填 {filled}/50 槽 · 召回推荐 {report.total_recommendations} 首",
                theme=theme,
            )
        )
        eff_pool = (report.effective_pool or report.pool).upper()
        parts.append(
            f'<text x="{bar_x:.1f}" y="{y + 61:.1f}" fill="{theme.text_muted}" '
            f'font-size="11" font-weight="600">生效池：{esc(eff_pool)} · 策略：{"自动阶段拆解" if report.strategy == "auto" else "自定义区间"} · 官方 DS 严格核算涨分</text>'
        )

    # Right summary pills inside milestone bar.
    rx = x + width - 294.0
    p1, _ = render_pill(
        rx,
        y + 23.0,
        f"共 {report.total_recommendations} 首",
        bg=theme.brand_soft_bg,
        border=theme.brand_soft_border,
        fg=theme.brand_primary,
        height=26.0,
        font_size=11.5,
        dot=theme.brand_primary,
    )
    eff_pool = (report.effective_pool or report.pool).upper()
    p2, _ = render_pill(
        rx + 104.0,
        y + 23.0,
        f"池：{eff_pool}",
        bg=theme.violet_bg if eff_pool == "B15" else theme.info_bg,
        border=theme.violet_border if eff_pool == "B15" else theme.info_border,
        fg=theme.violet_text if eff_pool == "B15" else theme.info_text,
        height=26.0,
        font_size=11.5,
    )
    empty_total = report.b35_empty_slots + report.b15_empty_slots
    p3, _ = render_pill(
        rx + 190.0,
        y + 23.0,
        f"空槽 {empty_total}" if empty_total > 0 else "B50 满编",
        bg=theme.positive_bg if empty_total > 0 else "#f1f5f9",
        border=theme.positive_border if empty_total > 0 else "#cbd5e1",
        fg=theme.positive_text if empty_total > 0 else "#475569",
        height=26.0,
        font_size=11.5,
    )
    parts.extend([p1, p2, p3])
    return "\n".join(parts)


def build_tier_card_svg(
    report: TierRecommendationReport,
    *,
    covers: Mapping[str, str] | None = None,
    max_tiers: int = 5,
    display_name: str | None = None,
    font_family: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> tuple[str, int, int]:
    """Build ``1600 x dynamic`` 5-column 0.1-DS tier recommendation poster SVG."""
    cover_map = covers or {}
    shown_tiers = list(report.tiers)[: max(1, int(max_tiers))]
    content_w = CANVAS_WIDTH - MARGIN_X * 2.0

    notice_parts: list[str] = []
    if report.stage_notice:
        notice_parts.append(report.stage_notice)
    if report.slot_fill_notice:
        notice_parts.append(report.slot_fill_notice)
    if not notice_parts and report.notes:
        notice_parts.append(report.notes[0])
    notice_text = "  |  ".join(notice_parts).replace("`", "")
    has_notice = bool(notice_text)

    # Pre-compute dynamic canvas height cleanly.
    cur_y = 24.0 + 104.0 + 12.0 + 72.0 + 14.0  # banner + milestone
    if has_notice:
        cur_y += 38.0 + 14.0
    if shown_tiers:
        for t_idx, tier in enumerate(shown_tiers):
            recs = list(tier.recommendations)
            rows = max(1, (len(recs) + COLS - 1) // COLS) if recs else 0
            cur_y += TIER_HEADER_H + 10.0
            if rows > 0:
                cur_y += rows * CARD_H + (rows - 1) * ROW_GAP
            else:
                cur_y += 58.0
            if t_idx < len(shown_tiers) - 1:
                cur_y += TIER_GAP
    else:
        cur_y += 180.0
    height = int(cur_y + 56.0)  # bottom padding + footer

    focus_label = _FOCUS_LABELS.get(report.focus, report.focus)
    aggr_label = _AGGR_LABELS.get(report.aggression, report.aggression)
    eff_pool = (report.effective_pool or report.pool).upper()
    subtitle = f"策略 {focus_label} · 强度 {aggr_label} · 生效池 {eff_pool} · 共 {report.total_recommendations} 首推荐"

    parts: list[str] = [
        svg_open(
            CANVAS_WIDTH,
            height,
            aria_label=f"Tier Recommendations Poster - {report.account_key}",
            font_family=font_family,
            theme=theme,
        ),
        render_canvas_shell(
            CANVAS_WIDTH,
            height,
            theme=theme,
            font_family=font_family,
            rating_for_plate=report.current_rating,
        ),
        _render_tier_banner(
            MARGIN_X,
            24.0,
            content_w,
            report,
            focus_label,
            aggr_label,
            subtitle,
            len(shown_tiers),
            theme,
            display_name_override=display_name,
        ),
    ]

    y = 140.0
    parts.append(_render_milestone_card(MARGIN_X, y, content_w, report, theme))
    y += 72.0 + 14.0

    if has_notice:
        parts.append(
            render_notice_bar(
                MARGIN_X,
                y,
                content_w,
                notice_text,
                tone="blue" if report.slot_fill_notice else "amber",
                badge="分档提示",
                height=38.0,
                theme=theme,
            )
        )
        y += 38.0 + 14.0

    if not shown_tiers:
        parts.extend(
            [
                render_panel(MARGIN_X, y, content_w, 160.0, rx=18.0, shadow=True, theme=theme),
                f'<text x="{CANVAS_WIDTH / 2:.1f}" y="{y + 72:.1f}" text-anchor="middle" '
                f'fill="{theme.text_primary}" font-size="18" font-weight="800">当前筛选条件下暂无推荐档位</text>',
                f'<text x="{CANVAS_WIDTH / 2:.1f}" y="{y + 102:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="13">可放宽定数区间、切换生效池 (all/b35/b15) 或调整黑名单后重试</text>',
            ]
        )
    else:
        for t_idx, tier in enumerate(shown_tiers):
            rs = role_style(tier.role, theme)
            r_label = tier.role_label or _ROLE_DEFAULT_LABELS.get(tier.role, tier.role)
            recs = list(tier.recommendations)

            # Tier colored section header bar.
            parts.extend(
                [
                    f'<rect x="{MARGIN_X:.1f}" y="{y:.1f}" width="{content_w:.1f}" height="{TIER_HEADER_H:.1f}" '
                    f'rx="12" fill="{rs.bg}" stroke="{rs.border}" stroke-width="1.4"/>',
                    f'<rect x="{MARGIN_X:.1f}" y="{y + 7:.1f}" width="5" height="{TIER_HEADER_H - 14:.1f}" '
                    f'rx="2.5" fill="{rs.accent}"/>',
                    f'<rect x="{MARGIN_X + 14:.1f}" y="{y + 9:.1f}" width="84" height="24" rx="12" fill="{rs.badge_bg}"/>',
                    f'<text x="{MARGIN_X + 56:.1f}" y="{y + 25.0:.1f}" text-anchor="middle" '
                    f'fill="{rs.badge_fg}" font-size="12.5" font-weight="800">{tier.ds:.1f} 档</text>',
                    f'<text x="{MARGIN_X + 110:.1f}" y="{y + 26.2:.1f}" fill="{rs.text}" '
                    f'font-size="15.0" font-weight="800">{esc(truncate_visual(r_label, 22.0))}</text>',
                    f'<text x="{CANVAS_WIDTH - MARGIN_X - 18:.1f}" y="{y + 25.5:.1f}" text-anchor="end" '
                    f'fill="{rs.text}" font-size="12.0" font-weight="700">'
                    f'召回池 {tier.candidate_pool_size} 首 · 展示 {len(recs)} 首</text>',
                ]
            )
            y += TIER_HEADER_H + 10.0

            if not recs:
                parts.extend(
                    [
                        f'<rect x="{MARGIN_X:.1f}" y="{y:.1f}" width="{content_w:.1f}" height="52" '
                        f'rx="12" fill="#ffffff" fill-opacity="0.72" stroke="{theme.card_divider}" stroke-width="1.2" stroke-dasharray="5 4"/>',
                        f'<text x="{CANVAS_WIDTH / 2:.1f}" y="{y + 30.5:.1f}" text-anchor="middle" '
                        f'fill="{theme.text_muted}" font-size="12.5" font-weight="600">该定数档暂无符合条件的推荐谱面</text>',
                    ]
                )
                y += 58.0
            else:
                for idx, rec in enumerate(recs):
                    row = idx // COLS
                    col = idx % COLS
                    cx = MARGIN_X + col * (CARD_W + COL_GAP)
                    cy = y + row * (CARD_H + ROW_GAP)

                    if rec.is_patch:
                        status_badge, status_tone, card_state = "补分", "amber", "played_patchable"
                    elif rec.personal_dividend >= 0.08:
                        status_badge, status_tone, card_state = "吃分", "green", "default"
                    elif tier.role == "stretch":
                        status_badge, status_tone, card_state = "冲刺", "amber", "default"
                    else:
                        status_badge, status_tone, card_state = "推荐", "blue", "default"

                    if rec.current_achievement is not None:
                        subline = f"现 {rec.current_achievement:.2f}%"
                    elif rec.sssp_rate is not None:
                        subline = f"SSS+率 {rec.sssp_rate * 100:.1f}%"
                    elif rec.cnt > 0:
                        subline = f"样本 {rec.cnt}"
                    else:
                        subline = rec.chart_uid

                    footer_tag, footer_tone = _build_footer_tag(rec)
                    parts.append(
                        render_song_card(
                            cx,
                            cy,
                            width=CARD_W,
                            height=CARD_H,
                            chart_uid=rec.chart_uid,
                            title=rec.title,
                            chart_type=rec.chart_type,
                            level_index=rec.level_index,
                            pool=rec.pool,
                            ds=rec.ds,
                            fit_diff=rec.fit_diff,
                            personal_diff=rec.personal_diff,
                            personal_dividend=rec.personal_dividend,
                            cover_href=cover_map.get(rec.chart_uid),
                            rank_label=f"#{idx + 1}",
                            status_badge=status_badge,
                            status_tone=status_tone,
                            card_state=card_state,
                            subline=subline,
                            focal_chips=_pick_gain_chips(rec, theme),
                            footer_tag=footer_tag,
                            footer_tag_tone=footer_tone,
                            theme=theme,
                            clip_id=safe_svg_id(f"t{t_idx}-{idx}-{rec.chart_uid}", prefix="tier"),
                        )
                    )
                rows = (len(recs) + COLS - 1) // COLS
                y += rows * CARD_H + (rows - 1) * ROW_GAP

            if t_idx < len(shown_tiers) - 1:
                y += TIER_GAP

    hidden_tiers = len(report.tiers) - len(shown_tiers)
    extra = f"定数分档海报 · {len(shown_tiers)} 档"
    if hidden_tiers > 0:
        extra += f"（另 {hidden_tiers} 档未展开）"
    parts.append(render_footer(CANVAS_WIDTH, height, theme=theme, extra_text=extra))
    parts.append(svg_close())
    return "\n".join(parts), CANVAS_WIDTH, height


def _render_tier_banner(
    x: float,
    y: float,
    width: float,
    report: TierRecommendationReport,
    focus_label: str,
    aggr_label: str,
    subtitle: str,
    shown_tier_count: int,
    theme: CardTheme,
    *,
    display_name_override: str | None = None,
) -> str:
    """Render banner with accurate B35/B15 floor & count (without fabricating pool totals)."""
    h = 104.0
    safe_rating = max(0, int(report.current_rating))
    tier = rating_tier_style(safe_rating)
    parts: list[str] = [
        render_panel(x, y, width, h, rx=20.0, shadow=True, theme=theme),
        f'<rect x="{x + 1.5:.1f}" y="{y + 18:.1f}" width="5.5" height="{h - 36:.1f}" '
        f'rx="2.75" fill="url(#brand-grad)"/>',
        f'<circle cx="{x + 48:.1f}" cy="{y + h / 2:.1f}" r="25" fill="{theme.brand_soft_bg}" '
        f'stroke="{theme.brand_soft_border}" stroke-width="2"/>',
        f'<circle cx="{x + 48:.1f}" cy="{y + h / 2:.1f}" r="18" fill="none" '
        f'stroke="{theme.brand_primary}" stroke-width="2" stroke-dasharray="6 4"/>',
        f'<text x="{x + 48:.1f}" y="{y + h / 2 + 5:.1f}" text-anchor="middle" '
        f'fill="{theme.brand_primary}" font-size="13.5" font-weight="800">DX</text>',
    ]

    pool_w = 132.0
    b15_x = x + width - 18.0 - pool_w
    b35_x = b15_x - 10.0 - pool_w
    for bx, label, floor_val, cnt_val, cap, empty_cnt, accent, bg, border, fg in (
        (b35_x, "B35 地板", report.b35_floor, report.b35_count, 35, report.b35_empty_slots, theme.b35_accent, theme.b35_bg, theme.b35_border, theme.b35_fg),
        (b15_x, "B15 地板", report.b15_floor, report.b15_count, 15, report.b15_empty_slots, theme.b15_accent, theme.b15_bg, theme.b15_border, theme.b15_fg),
    ):
        sub_line = f"槽位 {cnt_val}/{cap}" + (f" · 空{empty_cnt}" if empty_cnt > 0 else "")
        parts.extend(
            [
                f'<rect x="{bx:.1f}" y="{y + 16:.1f}" width="{pool_w:.1f}" height="72" '
                f'rx="13" fill="{bg}" fill-opacity="0.58" stroke="{border}" stroke-width="1.2"/>',
                f'<rect x="{bx:.1f}" y="{y + 27:.1f}" width="4" height="50" rx="2" fill="{accent}"/>',
                f'<text x="{bx + 14:.1f}" y="{y + 38:.1f}" fill="{fg}" font-size="11" font-weight="800">{label}</text>',
                f'<text x="{bx + pool_w - 11:.1f}" y="{y + 42:.1f}" text-anchor="end" '
                f'fill="{theme.text_primary}" font-size="21" font-weight="800">{max(0, int(floor_val))}</text>',
                f'<text x="{bx + 14:.1f}" y="{y + 69:.1f}" fill="{theme.text_secondary}" font-size="11" font-weight="600">'
                f"{esc(sub_line)}</text>",
            ]
        )

    badge_w = 216.0
    fb_x = b35_x - 14.0 - badge_w
    right_sub = f"目标 {report.goal_rating} 分" if report.goal_rating else f"展示 {shown_tier_count} 个 0.1 档位"
    parts.extend(
        [
            f'<rect x="{fb_x:.1f}" y="{y + 16:.1f}" width="{badge_w:.1f}" height="72" '
            f'rx="13" fill="#f8fcff" stroke="{theme.brand_soft_border}" stroke-width="1.3"/>',
            f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 35:.1f}" text-anchor="middle" '
            f'fill="{theme.brand_primary}" font-size="10.5" font-weight="700">推荐定数范围</text>',
            f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 61:.1f}" text-anchor="middle" '
            f'fill="{theme.text_primary}" font-size="20" font-weight="800">{report.ds_min:.1f} – {report.ds_max:.1f}</text>',
            f'<text x="{fb_x + badge_w / 2:.1f}" y="{y + 79:.1f}" text-anchor="middle" '
            f'fill="{theme.text_muted}" font-size="10.5" font-weight="600">{esc(right_sub)}</text>',
        ]
    )

    plate_w, plate_h = 186.0, 68.0
    plate_x = fb_x - 16.0 - plate_w
    plate_y = y + (h - plate_h) / 2.0
    rating_str = str(safe_rating)
    parts.extend(
        [
            f'<rect x="{plate_x:.1f}" y="{plate_y + 3:.1f}" width="{plate_w:.1f}" height="{plate_h:.1f}" '
            f'rx="15" fill="{tier.shadow_color}" fill-opacity="0.18"/>',
            f'<rect x="{plate_x:.1f}" y="{plate_y:.1f}" width="{plate_w:.1f}" height="{plate_h:.1f}" '
            f'rx="15" fill="url(#rating-plate-grad)" stroke="{tier.border_color}" stroke-width="2"/>',
            f'<rect x="{plate_x + 2:.1f}" y="{plate_y + 2:.1f}" width="{plate_w - 4:.1f}" height="{plate_h * 0.48:.1f}" '
            f'rx="13" fill="url(#gloss-overlay)"/>',
            f'<rect x="{plate_x + 12:.1f}" y="{plate_y + 8:.1f}" width="76" height="17" rx="8.5" '
            f'fill="{tier.label_bg}" fill-opacity="0.88"/>',
            f'<text x="{plate_x + 50:.1f}" y="{plate_y + 20.5:.1f}" text-anchor="middle" '
            f'fill="{tier.label_fg}" font-size="9.5" font-weight="800" letter-spacing="0.6">{tier.label}</text>',
            f'<text x="{plate_x + plate_w - 13:.1f}" y="{plate_y + 20.5:.1f}" text-anchor="end" '
            f'fill="{tier.text_color}" fill-opacity="0.9" font-size="9.5" font-weight="700">RATING</text>',
            f'<text x="{plate_x + plate_w / 2:.1f}" y="{plate_y + 56.5:.1f}" text-anchor="middle" '
            f'fill="{tier.shadow_color}" fill-opacity="0.55" font-size="31" font-weight="900">{rating_str}</text>',
            f'<text x="{plate_x + plate_w / 2:.1f}" y="{plate_y + 55.0:.1f}" text-anchor="middle" '
            f'fill="{tier.text_color}" font-size="31" font-weight="900">{rating_str}</text>',
        ]
    )

    text_x = x + 88.0
    max_text_w = max(160.0, plate_x - text_x - 16.0)
    parts.append(
        f'<text x="{text_x:.1f}" y="{y + 28:.1f}" fill="{theme.brand_primary}" '
        'font-size="11" font-weight="800" letter-spacing="0.7">maimai DX · 0.1 定数分档推歌海报</text>'
    )
    display_name = truncate_visual(
        display_name_override or report.account_key or "Player",
        (max_text_w - 140.0) / 24.0,
    )
    parts.append(
        f'<text x="{text_x:.1f}" y="{y + 62:.1f}" fill="{theme.text_primary}" '
        f'font-size="25" font-weight="800">{esc(display_name)}</text>'
    )
    pill_x = text_x + visual_units(display_name) * 25.0 + 12.0
    avail = plate_x - pill_x - 14.0
    if avail >= 64.0:
        mp_svg, _ = render_pill(
            pill_x,
            y + 42.0,
            f"{focus_label} · {aggr_label}",
            bg=theme.warning_bg if report.focus == "patch" else theme.info_bg,
            border=theme.warning_border if report.focus == "patch" else theme.info_border,
            fg=theme.warning_text if report.focus == "patch" else theme.info_text,
            height=24.0,
            font_size=11.0,
            dot=theme.warning if report.focus == "patch" else theme.info,
            max_width=avail,
        )
        parts.append(mp_svg)
    parts.append(
        f'<text x="{text_x:.1f}" y="{y + 85:.1f}" fill="{theme.text_muted}" '
        f'font-size="12" font-weight="600">{esc(truncate_visual(subtitle, max_text_w / 12.0))}</text>'
    )
    return "\n".join(parts)


__all__ = ["CANVAS_WIDTH", "build_tier_card_svg"]
