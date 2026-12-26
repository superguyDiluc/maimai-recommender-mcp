"""Peer-rating B50 dual-section homework poster builder (1600 x dynamic, 5 cols)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from maimai_recommender_mcp.schema import PeerB50Entry, PeerB50Report, PlayerSnapshot
from maimai_recommender_mcp.viz.components import (
    MetricChip,
    esc,
    render_canvas_shell,
    render_footer,
    render_notice_bar,
    render_panel,
    render_pill,
    render_player_banner,
    render_progress_bar,
    render_song_card,
    safe_svg_id,
    svg_close,
    svg_open,
    truncate_visual,
)
from maimai_recommender_mcp.viz.themes import (
    CIRCLE_THEME,
    CardTheme,
    achievement_to_rank,
    rank_style,
)

CANVAS_WIDTH = 1600
MARGIN_X = 32.0
COLS = 5
CARD_W = 296.0
CARD_H = 132.0
COL_GAP = 14.0
ROW_GAP = 14.0
SECTION_HEADER_H = 42.0
SECTION_GAP = 24.0


def _pick_peer_focal_chips(entry: PeerB50Entry, theme: CardTheme) -> list[MetricChip]:
    """Build crisp focal metric chips reflecting the user's status on this homework chart."""
    freq_pct = f"{max(0.0, min(100.0, entry.freq * 100.0)):.0f}%"
    best_gain = max(entry.target_gains, key=lambda g: g.gain) if entry.target_gains else None
    sss_gain = next((g for g in entry.target_gains if g.label.upper() == "SSS"), None)
    sssp_gain = next((g for g in entry.target_gains if g.label.upper() == "SSS+"), None)
    pick_gain = sssp_gain or sss_gain or best_gain

    if entry.user_status == "in_b50":
        acc = entry.user_achievement
        rlabel = achievement_to_rank(acc) if acc is not None else "已入"
        rstyle = rank_style(rlabel)
        left = MetricChip(
            label=f"当前 {rlabel}",
            value=f"{acc:.2f}%" if acc is not None else "已入B50",
            bg=rstyle.bg,
            border=rstyle.border,
            label_fg=rstyle.fg,
            value_fg=rstyle.fg,
        )
        right = MetricChip(
            label="单曲分" if entry.user_rating is not None else "出现频度",
            value=f"{entry.user_rating}" if entry.user_rating is not None else freq_pct,
            bg=theme.positive_bg,
            border=theme.positive_border,
            label_fg=theme.positive_text,
            value_fg=theme.positive,
        )
        return [left, right]

    if entry.user_status == "played_patchable":
        acc = entry.user_achievement
        left = MetricChip(
            label="当前达成",
            value=f"{acc:.2f}%" if acc is not None else "待补",
            bg=theme.warning_bg,
            border=theme.warning_border,
            label_fg=theme.warning_text,
            value_fg="#b45309",
        )
        if pick_gain and pick_gain.gain > 0:
            right = MetricChip(
                label=f"{pick_gain.label} 补分",
                value=f"+{pick_gain.gain}",
                bg=theme.violet_bg if pick_gain.label.upper() == "SSS+" else theme.positive_bg,
                border=theme.violet_border if pick_gain.label.upper() == "SSS+" else theme.positive_border,
                label_fg=theme.violet_text if pick_gain.label.upper() == "SSS+" else theme.positive_text,
                value_fg=theme.violet if pick_gain.label.upper() == "SSS+" else theme.positive,
            )
        else:
            right = MetricChip(
                label="频度",
                value=freq_pct,
                bg=theme.info_bg,
                border=theme.info_border,
                label_fg=theme.info_text,
                value_fg=theme.brand_primary,
            )
        return [left, right]

    # unplayed or played_low -> emphasize peer frequency prominently!
    left = MetricChip(
        label="同分段频度",
        value=freq_pct,
        bg=theme.info_bg,
        border=theme.info_border,
        label_fg=theme.info_text,
        value_fg=theme.brand_primary,
    )
    if pick_gain and pick_gain.gain > 0:
        right = MetricChip(
            label=f"目标 {pick_gain.label}",
            value=f"+{pick_gain.gain}",
            bg=theme.violet_bg if pick_gain.label.upper() == "SSS+" else theme.positive_bg,
            border=theme.violet_border if pick_gain.label.upper() == "SSS+" else theme.positive_border,
            label_fg=theme.violet_text if pick_gain.label.upper() == "SSS+" else theme.positive_text,
            value_fg=theme.violet if pick_gain.label.upper() == "SSS+" else theme.positive,
        )
    elif entry.median_acc is not None:
        right = MetricChip(
            label="均达成",
            value=f"{entry.median_acc:.2f}%",
            bg="#f8fafc",
            border="#cbd5e1",
            label_fg="#64748b",
            value_fg="#334155",
        )
    else:
        right = MetricChip(
            label="参考层",
            value=entry.source_layer,
            bg="#f1f5f9",
            border="#cbd5e1",
            label_fg="#64748b",
            value_fg="#334155",
        )
    return [left, right]


def _render_section_grid(
    x: float,
    y: float,
    width: float,
    title: str,
    entries: Sequence[PeerB50Entry],
    *,
    accent: str,
    bg: str,
    border: str,
    text_color: str,
    covers: Mapping[str, str],
    prefix: str,
    theme: CardTheme,
) -> tuple[str, float]:
    """Render one B35 or B15 section header + 5-column grid; return ``(svg, used_h)``."""
    in_b50_cnt = sum(1 for e in entries if e.user_status == "in_b50")
    patch_cnt = sum(1 for e in entries if e.user_status == "played_patchable")
    unplayed_cnt = sum(1 for e in entries if e.user_status == "unplayed")

    parts: list[str] = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{SECTION_HEADER_H:.1f}" '
        f'rx="12" fill="{bg}" stroke="{border}" stroke-width="1.4"/>',
        f'<rect x="{x:.1f}" y="{y + 7:.1f}" width="5" height="{SECTION_HEADER_H - 14:.1f}" '
        f'rx="2.5" fill="{accent}"/>',
        f'<text x="{x + 18:.1f}" y="{y + 26.5:.1f}" fill="{text_color}" '
        f'font-size="16.0" font-weight="800">{esc(title)}</text>',
        f'<text x="{x + width - 18:.1f}" y="{y + 25.5:.1f}" text-anchor="end" '
        f'fill="{text_color}" font-size="12.0" font-weight="700">'
        f'已入 {in_b50_cnt} · 可补分 {patch_cnt} · 未玩 {unplayed_cnt}</text>',
    ]
    grid_y = y + SECTION_HEADER_H + 12.0
    if not entries:
        parts.extend(
            [
                f'<rect x="{x:.1f}" y="{grid_y:.1f}" width="{width:.1f}" height="74" '
                f'rx="13" fill="#ffffff" fill-opacity="0.72" stroke="{theme.card_divider}" stroke-width="1.2" stroke-dasharray="5 4"/>',
                f'<text x="{x + width / 2:.1f}" y="{grid_y + 42:.1f}" text-anchor="middle" '
                f'fill="{theme.text_muted}" font-size="13" font-weight="600">当前参考层暂无该池作业曲目</text>',
            ]
        )
        return "\n".join(parts), SECTION_HEADER_H + 12.0 + 74.0

    for idx, entry in enumerate(entries):
        row = idx // COLS
        col = idx % COLS
        cx = x + col * (CARD_W + COL_GAP)
        cy = grid_y + row * (CARD_H + ROW_GAP)

        if entry.user_status == "in_b50":
            badge, btone = "已入B50", "green"
        elif entry.user_status == "played_patchable":
            badge, btone = "可补分", "amber"
        elif entry.user_status == "unplayed":
            badge, btone = "必抄", "blue"
        else:
            badge, btone = "可冲", "muted"

        freq_str = f"频度 {entry.freq * 100:.0f}%"
        if entry.user_status == "played_patchable" and entry.user_achievement is not None:
            subline = f"现 {entry.user_achievement:.2f}% · {freq_str}"
        elif entry.median_acc is not None:
            subline = f"均 {entry.median_acc:.2f}% · {freq_str}"
        else:
            subline = f"{freq_str} · {entry.source_layer}"

        layer_tag = f"数据源 {entry.source_layer}"
        if entry.sample_count > 0:
            layer_tag += f" · n={entry.sample_count}"
        if entry.sssp_rate is not None:
            layer_tag += f" · SSS+{entry.sssp_rate * 100:.0f}%"

        ft_tone = (
            "green"
            if entry.user_status == "in_b50"
            else ("amber" if entry.user_status == "played_patchable" else "blue")
        )
        parts.append(
            render_song_card(
                cx,
                cy,
                width=CARD_W,
                height=CARD_H,
                chart_uid=entry.chart_uid,
                title=entry.title,
                chart_type=entry.chart_type,
                level_index=entry.level_index,
                pool=entry.pool,
                ds=entry.ds,
                fit_diff=entry.fit_diff,
                cover_href=covers.get(entry.chart_uid),
                rank_label=f"#{idx + 1}",
                status_badge=badge,
                status_tone=btone,
                card_state=entry.user_status,
                subline=subline,
                focal_chips=_pick_peer_focal_chips(entry, theme),
                footer_tag=layer_tag,
                footer_tag_tone=ft_tone,
                theme=theme,
                clip_id=safe_svg_id(f"{prefix}-{idx}-{entry.chart_uid}", prefix="peer"),
            )
        )

    rows = (len(entries) + COLS - 1) // COLS
    used_h = SECTION_HEADER_H + 12.0 + rows * CARD_H + (rows - 1) * ROW_GAP
    return "\n".join(parts), used_h


def build_peer_b50_card_svg(
    report: PeerB50Report,
    *,
    snapshot: PlayerSnapshot | None = None,
    covers: Mapping[str, str] | None = None,
    font_family: str | None = None,
    theme: CardTheme = CIRCLE_THEME,
) -> tuple[str, int, int]:
    """Build ``1600 x dynamic`` B35 + B15 peer homework poster SVG."""
    cover_map = covers or {}
    content_w = CANVAS_WIDTH - MARGIN_X * 2.0

    b35 = list(report.b35_entries)
    b15 = list(report.b15_entries)
    b35_done = sum(1 for e in b35 if e.user_status == "in_b50")
    b15_done = sum(1 for e in b15 if e.user_status == "in_b50")
    all_entries = b35 + b15
    total_patch = sum(1 for e in all_entries if e.user_status == "played_patchable")
    total_unplayed = sum(1 for e in all_entries if e.user_status == "unplayed")
    total_done = b35_done + b15_done

    layers_str = "/".join(report.source_layers_used) if report.source_layers_used else "L1"
    mode_pill = f"数据层 {layers_str}"
    mode_tone = "green" if "L2" in layers_str else ("violet" if "L3" in layers_str else "blue")

    notice_text = report.notes[0] if report.notes else ""
    has_notice = bool(notice_text)

    # Compute exact dynamic height.
    b35_rows = max(1, (len(b35) + COLS - 1) // COLS) if b35 else 0
    b15_rows = max(1, (len(b15) + COLS - 1) // COLS) if b15 else 0
    b35_h = SECTION_HEADER_H + 12.0 + (b35_rows * CARD_H + (b35_rows - 1) * ROW_GAP if b35_rows else 74.0)
    b15_h = SECTION_HEADER_H + 12.0 + (b15_rows * CARD_H + (b15_rows - 1) * ROW_GAP if b15_rows else 74.0)

    y_start = 24.0 + 104.0 + 12.0 + 74.0 + 14.0
    if has_notice:
        y_start += 38.0 + 14.0
    height = int(y_start + b35_h + SECTION_GAP + b15_h + 56.0)

    snap_total = snapshot.total_rating if snapshot else 0
    snap_b35 = snapshot.b35_rating if snapshot else 0
    snap_b35_floor = snapshot.b35_floor if snapshot else 0
    snap_b15 = snapshot.b15_rating if snapshot else 0
    snap_b15_floor = snapshot.b15_floor if snapshot else 0
    snap_b35_empty = max(0, 35 - len(snapshot.b35_uids)) if snapshot else 0
    snap_b15_empty = max(0, 15 - len(snapshot.b15_uids)) if snapshot else 0
    account_name = (snapshot.display_name or snapshot.account_key) if snapshot else (report.account_key or "Player")

    sample_parts: list[str] = []
    if report.peer_group_count > 0:
        sample_parts.append(f"标杆玩家 {report.peer_group_count} 人")
    if report.snapshot_sample_size > 0:
        sample_parts.append(f"快照样本 {report.snapshot_sample_size} 份")
    right_sub = " · ".join(sample_parts) if sample_parts else f"数据源 {layers_str}"

    subtitle = f"同分段高频 B50 抄作业参考 · B35 {len(b35)} 首 / B15 {len(b15)} 首"

    parts: list[str] = [
        svg_open(
            CANVAS_WIDTH,
            height,
            aria_label=f"Peer B50 Homework Poster - {report.target_bucket}",
            font_family=font_family,
            theme=theme,
        ),
        render_canvas_shell(
            CANVAS_WIDTH,
            height,
            theme=theme,
            font_family=font_family,
            rating_for_plate=snap_total,
        ),
        render_player_banner(
            MARGIN_X,
            24.0,
            content_w,
            account_key=account_name,
            total_rating=snap_total,
            b35_rating=snap_b35,
            b35_floor=snap_b35_floor,
            b15_rating=snap_b15,
            b15_floor=snap_b15_floor,
            b35_empty_slots=snap_b35_empty,
            b15_empty_slots=snap_b15_empty,
            subtitle=subtitle,
            right_badge_title="作业参考分段",
            right_badge_value=report.target_bucket,
            right_badge_sub=right_sub,
            mode_pill=mode_pill,
            mode_tone=mode_tone,
            eyebrow="maimai DX · 一键抄同分段 B50 作业海报",
            theme=theme,
        ),
    ]

    # Homework completion progress panel.
    py = 140.0
    parts.append(render_panel(MARGIN_X, py, content_w, 74.0, rx=16.0, shadow=True, theme=theme))
    bar_w = 500.0
    b35_ratio = b35_done / len(b35) if b35 else 0.0
    b15_ratio = b15_done / len(b15) if b15 else 0.0
    parts.append(
        render_progress_bar(
            MARGIN_X + 24.0,
            py + 18.0,
            bar_w,
            12.0,
            b35_ratio,
            fill_start=theme.b35_accent,
            fill_end="#38bdf8",
            grad_id="peer-b35-prog",
            label_left="B35 高频作业完成度",
            label_right=f"已入 {b35_done}/{len(b35)} ({b35_ratio * 100:.0f}%)",
            theme=theme,
        )
    )
    parts.append(
        render_progress_bar(
            MARGIN_X + 558.0,
            py + 18.0,
            bar_w,
            12.0,
            b15_ratio,
            fill_start=theme.b15_accent,
            fill_end="#c084fc",
            track_color="#f3e8ff",
            grad_id="peer-b15-prog",
            label_left="B15 高频作业完成度",
            label_right=f"已入 {b15_done}/{len(b15)} ({b15_ratio * 100:.0f}%)",
            theme=theme,
        )
    )

    # Legend status count pills on right.
    lx = MARGIN_X + 1094.0
    p_done, w1 = render_pill(
        lx, py + 24.0, f"已入 {total_done}",
        bg=theme.positive_bg, border=theme.positive_border, fg=theme.positive_text,
        height=26.0, font_size=11.5, dot=theme.positive,
    )
    p_patch, w2 = render_pill(
        lx + w1 + 10.0, py + 24.0, f"可补分 {total_patch}",
        bg=theme.warning_bg, border=theme.warning_border, fg=theme.warning_text,
        height=26.0, font_size=11.5, dot=theme.warning,
    )
    p_new, _ = render_pill(
        lx + w1 + w2 + 20.0, py + 24.0, f"未玩必抄 {total_unplayed}",
        bg=theme.info_bg, border=theme.info_border, fg=theme.info_text,
        height=26.0, font_size=11.5, dot=theme.info,
    )
    parts.extend([p_done, p_patch, p_new])

    y = py + 74.0 + 14.0
    if has_notice:
        parts.append(
            render_notice_bar(
                MARGIN_X,
                y,
                content_w,
                truncate_visual(notice_text, 92.0),
                tone="blue",
                badge="参考说明",
                height=38.0,
                theme=theme,
            )
        )
        y += 38.0 + 14.0

    # Upper Grid: B35.
    b35_svg, b35_used = _render_section_grid(
        MARGIN_X,
        y,
        content_w,
        f"B35 旧曲高频作业 · {len(b35)} 首",
        b35,
        accent=theme.b35_accent,
        bg=theme.b35_bg,
        border=theme.b35_border,
        text_color=theme.b35_fg,
        covers=cover_map,
        prefix="pb35",
        theme=theme,
    )
    parts.append(b35_svg)
    y += b35_used + SECTION_GAP

    # Lower Grid: B15.
    b15_svg, _ = _render_section_grid(
        MARGIN_X,
        y,
        content_w,
        f"B15 新曲高频作业 · {len(b15)} 首",
        b15,
        accent=theme.b15_accent,
        bg=theme.b15_bg,
        border=theme.b15_border,
        text_color=theme.b15_fg,
        covers=cover_map,
        prefix="pb15",
        theme=theme,
    )
    parts.append(b15_svg)

    parts.append(
        render_footer(
            CANVAS_WIDTH,
            height,
            theme=theme,
            extra_text=f"同分段作业参考 · {report.target_bucket} ({layers_str})",
        )
    )
    parts.append(svg_close())
    return "\n".join(parts), CANVAS_WIDTH, height


__all__ = ["CANVAS_WIDTH", "build_peer_b50_card_svg"]
