"""Application service coordinating store, adapters, merger, engines, and radar rendering."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from maimai_recommender_mcp.adapters.arcade_qr import ArcadeQrAdapter
from maimai_recommender_mcp.adapters.base import AdapterRegistry
from maimai_recommender_mcp.adapters.diving_fish import DivingFishAdapter
from maimai_recommender_mcp.adapters.dxrating import DXRatingAdapter
from maimai_recommender_mcp.adapters.lxns import LxnsAdapter
from maimai_recommender_mcp.config import Settings, get_settings
from maimai_recommender_mcp.data.merger import CatalogMerger, CatalogSyncResult, build_source_id_index
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.engine.peer_b50 import PeerB50Engine
from maimai_recommender_mcp.engine.talent_tree import TalentTreeEngine
from maimai_recommender_mcp.engine.tier_recommender import (
    TierRecommenderEngine,
    format_tier_report_markdown,
)
from maimai_recommender_mcp.net.router import SmartHttpRouter
from maimai_recommender_mcp.schema import (
    AggressionLevel,
    CanonicalChart,
    ChartFitReport,
    DIFFICULTY_NAMES,
    PeerB50Report,
    PeerGroupMember,
    PlayerSnapshot,
    Playlist,
    PoolType,
    TalentTreeReport,
    TierRecommendationReport,
    UserPrefs,
)
from maimai_recommender_mcp.viz.assets import CoverCache, FontManager, load_cover_data_uris
from maimai_recommender_mcp.viz.cards import (
    build_chart_fit_card_svg,
    build_peer_b50_card_svg,
    build_talent_card_svg,
    build_tier_card_svg,
)
from maimai_recommender_mcp.viz.radar import render_talent_radar
from maimai_recommender_mcp.viz.renderer import RenderResult, SvgRasterizer

OutputFormat = Literal["image", "text", "both"]

_B50_ONLY_TOP_NOTICE = (
    "> ⚠️ 当前仅基于公开 B50（50 首最佳成绩）分析，以优势牵引为主；"
    "完整短板诊断与 B50 外补分需同步全量成绩。"
)

_DIFFICULTY_ALIASES: dict[str, int] = {
    "0": 0,
    "bas": 0,
    "basic": 0,
    "绿": 0,
    "1": 1,
    "adv": 1,
    "advanced": 1,
    "黄": 1,
    "2": 2,
    "exp": 2,
    "expert": 2,
    "红": 2,
    "3": 3,
    "mas": 3,
    "master": 3,
    "紫": 3,
    "4": 4,
    "rem": 4,
    "re:m": 4,
    "remas": 4,
    "remaster": 4,
    "re:master": 4,
    "白": 4,
}

_SHORT_DIFF: dict[int, str] = {
    0: "BAS",
    1: "ADV",
    2: "EXP",
    3: "MAS",
    4: "Re:M",
}


def parse_difficulty(difficulty: str | int | None) -> int | None:
    """Parse user-supplied difficulty label/index into canonical `0..4` or `None`."""
    if difficulty is None:
        return None
    if isinstance(difficulty, bool):
        raise ValueError(f"Invalid difficulty value: {difficulty!r}")
    if isinstance(difficulty, int):
        if 0 <= difficulty <= 4:
            return difficulty
        raise ValueError(f"Difficulty index must be between 0 and 4, got {difficulty}")
    cleaned = difficulty.strip().lower()
    if not cleaned:
        return None
    if cleaned in _DIFFICULTY_ALIASES:
        return _DIFFICULTY_ALIASES[cleaned]
    raise ValueError(
        f"Unrecognized difficulty {difficulty!r}. Use 0-4 or basic/advanced/expert/master/remaster."
    )


def _is_b50_only_note(note: str) -> bool:
    return "B50-only" in note or "仅基于公开 B50" in note or "最佳 50 首样本" in note


def _append_saved_path(text: str, saved_path: Path | None) -> str:
    if saved_path is None:
        return text
    return f"{text}\n- **已保存图片**：`{saved_path}`"


def _select_representative_charts(
    snapshot: PlayerSnapshot,
    charts_by_uid: dict[str, CanonicalChart],
    *,
    limit: int = 3,
) -> tuple[list[CanonicalChart], list[dict[str, Any]]]:
    """Select top B50 charts sorted by official Rating & achievement for the talent poster."""
    b35_set = set(snapshot.b35_uids)
    b15_set = set(snapshot.b15_uids)
    b50_scores = [
        s
        for s in snapshot.scores
        if (s.in_b50 or s.chart_uid in b35_set or s.chart_uid in b15_set)
        and s.chart_uid in charts_by_uid
    ]
    if not b50_scores:
        b50_scores = [s for s in snapshot.scores if s.chart_uid in charts_by_uid]
    b50_scores.sort(key=lambda s: (s.official_rating, s.achievement, s.chart_uid), reverse=True)

    selected_charts: list[CanonicalChart] = []
    rep_items: list[dict[str, Any]] = []
    for score in b50_scores[:limit]:
        chart = charts_by_uid[score.chart_uid]
        is_b15 = bool(score.is_b15 or score.chart_uid in b15_set or chart.is_new)
        selected_charts.append(chart)
        rep_items.append(
            {
                "chart_uid": chart.chart_uid,
                "title": chart.title,
                "chart_type": chart.chart_type,
                "level_index": chart.level_index,
                "ds": chart.ds,
                "fit_diff": chart.fit_diff,
                "is_new": is_b15,
                "pool": "b15" if is_b15 else "b35",
                "achievement": score.achievement,
                "rating": score.official_rating,
            }
        )
    return selected_charts, rep_items


def _format_talent_tree_markdown(
    report: TalentTreeReport,
    *,
    is_full_records: bool = True,
) -> str:
    lines: list[str] = [f"### 个人天赋树 · `{report.account_key}`"]
    if not is_full_records:
        lines.append(_B50_ONLY_TOP_NOTICE)
    lines.extend(
        [
            (
                f"**Rating：{report.total_rating}**"
                f"（B35 `{report.b35_rating}` / 地板 `{report.b35_floor}` / 中位 `{report.b35_median:.1f}`"
                f" ｜ B15 `{report.b15_rating}` / 地板 `{report.b15_floor}` / 中位 `{report.b15_median:.1f}`）"
            ),
            (
                f"样本数：`{report.sample_scores_count}` ｜ 前 15 均定数：`{report.top15_avg_ds:.2f}`"
                + (f" ｜ 平均拟合定数：`{report.avg_fit_diff:.2f}`" if report.avg_fit_diff is not None else "")
            ),
        ]
    )
    if report.slot_fill_notice:
        lines.append(f"> {report.slot_fill_notice}")
    if report.dimensions:
        lines.append("\n| 维度 | 评分 | 体感偏移 (`personal_diff`) | 样本 | 置信度 |")
        lines.append("| :--- | :---: | :---: | :---: | :---: |")
        for dim in report.dimensions:
            # Sign convention: personal_diff = fit_diff - bias
            offset = -dim.bias
            offset_str = f"{offset:+.2f}" if abs(offset) >= 0.005 else "0.00"
            lines.append(
                f"| {dim.label} | `{dim.score:.0f}` | `{offset_str}` | {dim.sample_count} | {dim.confidence:.0%} |"
            )

    if report.strengths:
        lines.append(f"\n- **强项**：{'、'.join(report.strengths)}")
    if report.weaknesses:
        lines.append(f"- **短板**：{'、'.join(report.weaknesses)}")
    if report.tag_biases:
        sorted_tags = sorted(report.tag_biases.items(), key=lambda kv: abs(kv[1]), reverse=True)[:8]
        tag_parts = [f"`{tag}` `{-bias:+.2f}`" for tag, bias in sorted_tags]
        lines.append(f"- **高阶社区 Tag 偏移**：{' ｜ '.join(tag_parts)}")
    for note in report.notes:
        if not is_full_records and _is_b50_only_note(note):
            continue
        lines.append(f"> {note}")
    return "\n".join(lines)


def _format_talent_tree_summary(
    report: TalentTreeReport,
    *,
    is_full_records: bool,
    saved_path: Path | None = None,
) -> str:
    lines: list[str] = [f"### 个人天赋树 · `{report.account_key}`"]
    if not is_full_records:
        lines.append(_B50_ONLY_TOP_NOTICE)
    empty_total = report.b35_empty_slots + report.b15_empty_slots
    slot_seg = (
        f" ｜ 空槽 `{empty_total}`（B35 `{report.b35_empty_slots}` / B15 `{report.b15_empty_slots}`）"
        if empty_total > 0
        else ""
    )
    lines.append(
        f"Rating **`{report.total_rating}`** ｜ B35 地板 `{report.b35_floor}` / B15 地板 `{report.b15_floor}`{slot_seg}"
    )
    strong_txt = "、".join(report.strengths[:3]) if report.strengths else "暂无突出强项"
    weak_txt = "、".join(report.weaknesses[:3]) if report.weaknesses else "暂无明显短板"
    lines.append(f"强项：{strong_txt} ｜ 短板：{weak_txt}")
    return _append_saved_path("\n".join(lines), saved_path)


def _format_tier_summary(
    report: TierRecommendationReport,
    *,
    max_tiers: int,
    saved_path: Path | None = None,
) -> str:
    eff_pool = (report.effective_pool or report.pool).upper()
    goal_seg = f" → 目标 `{report.goal_rating}`" if report.goal_rating else ""
    lines: list[str] = [
        f"### 定数分档推歌 · `{report.account_key}`（`{report.ds_min:.1f}–{report.ds_max:.1f}` / `{eff_pool}`{goal_seg}）",
        (
            f"当前 Rating **`{report.current_rating}`** ｜ B35 地板 `{report.b35_floor}` / B15 地板 `{report.b15_floor}`"
            f" ｜ 推荐 **`{report.total_recommendations}`** 首（展示前 `{min(len(report.tiers), max_tiers)}` 档）"
        ),
    ]
    top_picks: list[str] = []
    for tier in report.tiers[:max_tiers]:
        for rec in tier.recommendations:
            top_picks.append(f"{rec.title} (`{rec.chart_uid}`)")
            if len(top_picks) >= 3:
                break
        if len(top_picks) >= 3:
            break
    if top_picks:
        lines.append(f"精选：{'、'.join(top_picks)}")
    return _append_saved_path("\n".join(lines), saved_path)


def _format_peer_b50_summary(
    report: PeerB50Report,
    *,
    saved_path: Path | None = None,
) -> str:
    layers = ", ".join(report.source_layers_used) or "none"
    b35_done = sum(1 for e in report.b35_entries if e.user_status == "in_b50")
    b15_done = sum(1 for e in report.b15_entries if e.user_status == "in_b50")
    lines: list[str] = [
        f"### 同分段高频 B50 参考 · `{report.target_bucket}`",
        (
            f"账号：`{report.account_key}` ｜ 数据层：`{layers}`"
            f" ｜ B35 已入 `{b35_done}/{len(report.b35_entries)}` · B15 已入 `{b15_done}/{len(report.b15_entries)}`"
        ),
    ]
    return _append_saved_path("\n".join(lines), saved_path)


def _format_chart_fit_summary(
    report: ChartFitReport,
    *,
    saved_path: Path | None = None,
) -> str:
    chart = report.chart
    diff_name = DIFFICULTY_NAMES.get(chart.level_index, str(chart.level_index))
    fit_str = f"{report.fit_diff:.2f}" if report.fit_diff is not None else "-"
    gain_seg = ""
    if report.target_gains:
        best = max(report.target_gains, key=lambda g: g.gain)
        if best.gain > 0:
            gain_seg = f" ｜ 最高净涨 `{best.label} +{best.gain}`"
    lines: list[str] = [
        f"### 单曲深度体检 · {chart.title} [{diff_name} {chart.chart_type.upper()}] `{chart.chart_uid}`",
        f"公式：`ds {report.ds:.1f}` / 拟合 `{fit_str}` / 体感 **`{report.personal_diff:.2f}`**{gain_seg}",
        f"结论：{report.verdict}",
    ]
    return _append_saved_path("\n".join(lines), saved_path)


def _build_talent_structured(
    report: TalentTreeReport,
    snapshot: PlayerSnapshot,
    representative_items: Sequence[dict[str, Any]],
    *,
    output_format: OutputFormat,
    saved_path: Path | None = None,
) -> dict[str, Any]:
    return {
        "tool": "get_player_talent_tree",
        "account_key": report.account_key,
        "display_name": snapshot.display_name,
        "is_full_records": snapshot.is_full_records,
        "output_format": output_format,
        "total_rating": report.total_rating,
        "b35_rating": report.b35_rating,
        "b15_rating": report.b15_rating,
        "b35_floor": report.b35_floor,
        "b15_floor": report.b15_floor,
        "b35_median": report.b35_median,
        "b15_median": report.b15_median,
        "b35_count": report.b35_count,
        "b15_count": report.b15_count,
        "b35_empty_slots": report.b35_empty_slots,
        "b15_empty_slots": report.b15_empty_slots,
        "sample_scores_count": report.sample_scores_count,
        "top15_avg_ds": report.top15_avg_ds,
        "avg_fit_diff": report.avg_fit_diff,
        "dimensions": [
            {
                "key": d.key,
                "label": d.label,
                "score": round(d.score, 2),
                "bias": round(d.bias, 4),
                "offset": round(-d.bias, 4),
                "sample_count": d.sample_count,
                "confidence": round(d.confidence, 4),
            }
            for d in report.dimensions
        ],
        "strengths": list(report.strengths),
        "weaknesses": list(report.weaknesses),
        "tag_biases": {k: round(v, 4) for k, v in report.tag_biases.items()},
        "representative_charts": list(representative_items),
        "slot_fill_notice": report.slot_fill_notice,
        "saved_image_path": str(saved_path) if saved_path is not None else None,
    }


def _build_tier_structured(
    report: TierRecommendationReport,
    *,
    output_format: OutputFormat,
    saved_path: Path | None = None,
) -> dict[str, Any]:
    return {
        "tool": "recommend_by_ds_tiers",
        "account_key": report.account_key,
        "output_format": output_format,
        "strategy": report.strategy,
        "current_rating": report.current_rating,
        "goal_rating": report.goal_rating,
        "stage_target_rating": report.stage_target_rating,
        "aggression": report.aggression,
        "ds_min": report.ds_min,
        "ds_max": report.ds_max,
        "pool": report.pool,
        "effective_pool": report.effective_pool or report.pool,
        "focus": report.focus,
        "b35_floor": report.b35_floor,
        "b15_floor": report.b15_floor,
        "b35_count": report.b35_count,
        "b15_count": report.b15_count,
        "b35_empty_slots": report.b35_empty_slots,
        "b15_empty_slots": report.b15_empty_slots,
        "total_recommendations": report.total_recommendations,
        "slot_fill_notice": report.slot_fill_notice,
        "stage_notice": report.stage_notice,
        "tiers": [
            {
                "ds": t.ds,
                "role": t.role,
                "role_label": t.role_label,
                "candidate_pool_size": t.candidate_pool_size,
                "recommendations": [
                    {
                        "chart_uid": r.chart_uid,
                        "title": r.title,
                        "chart_type": r.chart_type,
                        "level_index": r.level_index,
                        "pool": r.pool,
                        "ds": r.ds,
                        "fit_diff": r.fit_diff,
                        "personal_diff": r.personal_diff,
                        "inflate_bonus": r.inflate_bonus,
                        "personal_bias": r.personal_bias,
                        "personal_dividend": r.personal_dividend,
                        "current_achievement": r.current_achievement,
                        "current_rating": r.current_rating,
                        "is_new": r.is_new,
                        "is_patch": r.is_patch,
                        "sss_rate": r.sss_rate,
                        "sssp_rate": r.sssp_rate,
                        "cnt": r.cnt,
                        "tags": list(r.tags),
                        "matched_strengths": list(r.matched_strengths),
                        "matched_weaknesses": list(r.matched_weaknesses),
                        "peer_freq": r.peer_freq,
                        "target_gains": [g.model_dump(mode="json") for g in r.target_gains],
                    }
                    for r in t.recommendations
                ],
            }
            for t in report.tiers
        ],
        "saved_image_path": str(saved_path) if saved_path is not None else None,
    }


def _build_peer_b50_structured(
    report: PeerB50Report,
    *,
    output_format: OutputFormat,
    saved_path: Path | None = None,
) -> dict[str, Any]:
    def _dump_entry(e: Any) -> dict[str, Any]:
        return {
            "chart_uid": e.chart_uid,
            "title": e.title,
            "chart_type": e.chart_type,
            "level_index": e.level_index,
            "pool": e.pool,
            "ds": e.ds,
            "fit_diff": e.fit_diff,
            "freq": e.freq,
            "median_acc": e.median_acc,
            "source_layer": e.source_layer,
            "user_status": e.user_status,
            "user_achievement": e.user_achievement,
            "user_rating": e.user_rating,
            "target_gains": [g.model_dump(mode="json") for g in e.target_gains],
        }

    return {
        "tool": "get_peer_b50_reference",
        "account_key": report.account_key,
        "output_format": output_format,
        "target_bucket": report.target_bucket,
        "source_layers_used": list(report.source_layers_used),
        "peer_group_count": report.peer_group_count,
        "snapshot_sample_size": report.snapshot_sample_size,
        "notes": list(report.notes),
        "b35_entries": [_dump_entry(e) for e in report.b35_entries],
        "b15_entries": [_dump_entry(e) for e in report.b15_entries],
        "saved_image_path": str(saved_path) if saved_path is not None else None,
    }


def _build_chart_fit_structured(
    report: ChartFitReport,
    *,
    account_key: str,
    alternatives: Sequence[CanonicalChart] = (),
    output_format: OutputFormat,
    saved_path: Path | None = None,
) -> dict[str, Any]:
    chart = report.chart
    return {
        "tool": "explain_chart_fit",
        "account_key": account_key,
        "output_format": output_format,
        "chart_uid": chart.chart_uid,
        "title": chart.title,
        "chart_type": chart.chart_type,
        "level_index": chart.level_index,
        "pool": report.pool,
        "ds": report.ds,
        "fit_diff": report.fit_diff,
        "personal_diff": report.personal_diff,
        "inflate_bonus": report.inflate_bonus,
        "personal_bias": report.personal_bias,
        "personal_dividend": report.personal_dividend,
        "current_achievement": report.current_achievement,
        "current_rating": report.current_rating,
        "in_b50": report.in_b50,
        "floor_rating": report.floor_rating,
        "verdict": report.verdict,
        "tags": list(chart.tags),
        "dimension_impacts": dict(report.dimension_impacts),
        "tag_impacts": dict(report.tag_impacts),
        "target_gains": [g.model_dump(mode="json") for g in report.target_gains],
        "reasons": list(report.reasons),
        "alternatives": [c.chart_uid for c in alternatives[:5]],
        "saved_image_path": str(saved_path) if saved_path is not None else None,
    }


def _format_peer_b50_markdown(report: PeerB50Report) -> str:
    status_label = {
        "in_b50": "已入B50",
        "played_patchable": "可补分",
        "played_low": "已打",
        "unplayed": "未游玩",
    }
    layers = ", ".join(report.source_layers_used) or "none"
    lines: list[str] = [
        f"### 同分段高频 B50 参考 · `{report.target_bucket}`",
        (
            f"账号：`{report.account_key}` ｜ 数据层：`{layers}`"
            + (f" ｜ L2 标杆 `{report.peer_group_count}` 人" if report.peer_group_count else "")
            + (f" ｜ L3 样本 `{report.snapshot_sample_size}`" if report.snapshot_sample_size else "")
        ),
    ]
    for note in report.notes:
        lines.append(f"> {note}")

    for title, entries in (("B35 高频参考", report.b35_entries), ("B15 高频参考", report.b15_entries)):
        if not entries:
            continue
        lines.append(f"\n#### {title}（Top {len(entries)}）")
        for idx, e in enumerate(entries, start=1):
            short_diff = _SHORT_DIFF.get(e.level_index, str(e.level_index))
            fit_str = f"{e.fit_diff:.2f}" if e.fit_diff is not None else "-"
            st = status_label.get(e.user_status, e.user_status)
            acc_str = f" `{e.user_achievement:.2f}%`" if e.user_achievement is not None else ""
            gain_str = ""
            if e.target_gains:
                gain_str = " ｜ " + " / ".join(f"{g.label} `+{g.gain}`" for g in e.target_gains)
            lines.append(
                f"{idx}. **{e.title} [{short_diff} {e.chart_type.upper()}]** `{e.chart_uid}` "
                f"`ds {e.ds:.1f} / 拟合 {fit_str}` ｜ 频度 `{e.freq * 100:.0f}%` ({e.source_layer}) "
                f"｜ [{st}]{acc_str}{gain_str}"
            )
    return "\n".join(lines)


def _format_chart_fit_markdown(report: ChartFitReport, alternatives: Sequence[CanonicalChart] = ()) -> str:
    chart = report.chart
    diff_name = DIFFICULTY_NAMES.get(chart.level_index, str(chart.level_index))
    fit_str = f"{report.fit_diff:.2f}" if report.fit_diff is not None else "-"
    lines: list[str] = [
        f"### 单曲深度体检 · {chart.title} [{diff_name} {chart.chart_type.upper()} / {report.pool.upper()}] `{chart.chart_uid}`",
        f"**结论**：{report.verdict}",
        (
            f"- **三维难度**：官方 `ds {report.ds:.1f}` ｜ 拟合 `{fit_str}` ｜ "
            f"个人体感 **`{report.personal_diff:.2f}`**"
        ),
        (
            f"- **上分红利**：全网虚高 `{report.inflate_bonus:+.2f}` ｜ "
            f"个人偏移 `{report.personal_bias:+.2f}` ｜ "
            f"个人总红利 **`{report.personal_dividend:+.2f}`**"
        ),
        (
            f"- **当前状态**："
            + (
                f"`{report.current_achievement:.4f}%`（官方 Rating `{report.current_rating}`"
                f"{'，已在 B50' if report.in_b50 else ''}）"
                if report.current_achievement is not None
                else "未游玩"
            )
            + f" ｜ 对应池地板 `{report.floor_rating}`"
        ),
    ]
    if chart.tags:
        lines.append(f"- **谱面标签**：{'、'.join(chart.tags)}")
    if report.dimension_impacts:
        parts = [f"`{k}` `{v:+.2f}`" for k, v in report.dimension_impacts.items()]
        lines.append(f"- **7 维属性影响**：{' ｜ '.join(parts)}")
    if report.tag_impacts:
        parts = [f"`{k}` `{v:+.2f}`" for k, v in report.tag_impacts.items()]
        lines.append(f"- **Tag 影响**：{' ｜ '.join(parts)}")
    if report.target_gains:
        gain_parts = [
            f"**{g.label} ({g.achievement:.1f}%)**：`{g.rating}`（净涨 **`+{g.gain}`**"
            + (f"，差 `{g.acc_delta:.2f}%`" if g.acc_delta is not None else "")
            + "）"
            for g in report.target_gains
        ]
        lines.append("- **官方 Rating 涨分测算**：" + " ｜ ".join(gain_parts))
    for reason in report.reasons:
        lines.append(f"  - {reason}")
    if alternatives:
        alt_labels = [
            f"`{c.chart_uid}` ({c.title} [{_SHORT_DIFF.get(c.level_index, c.level_index)} {c.chart_type.upper()}])"
            for c in alternatives[:5]
        ]
        lines.append(f"\n> 其他匹配谱面：{'、'.join(alt_labels)}")
    return "\n".join(lines)


class RecommenderService:
    """High-level application service backing all 8 MCP tools."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        store: SQLiteStore | None = None,
        diving_fish: DivingFishAdapter | None = None,
        dxrating: DXRatingAdapter | None = None,
        lxns: LxnsAdapter | None = None,
        arcade_qr: ArcadeQrAdapter | None = None,
        router: SmartHttpRouter | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self._owns_store = store is None
        self.store = store or SQLiteStore(self.settings.db_path)

        if router is not None:
            self.router = router
            self._owns_router = False
        elif http_client is not None:
            self.router = SmartHttpRouter(
                network_mode=self.settings.network_mode,
                overseas_proxy=self.settings.overseas_proxy,
                custom_ca_bundle=self.settings.custom_ca_bundle,
                domestic_domains=(
                    self.settings.diving_fish_base_url,
                    self.settings.lxns_base_url,
                ),
                client=http_client,
            )
            self._owns_router = False
        else:
            self.router = SmartHttpRouter.from_settings(self.settings)
            self._owns_router = True

        self.diving_fish = diving_fish or DivingFishAdapter(
            username=self.settings.diving_fish_username,
            import_token=self.settings.diving_fish_import_token,
            base_url=self.settings.diving_fish_base_url,
            router=self.router,
        )
        self.dxrating = dxrating or DXRatingAdapter(
            url=self.settings.dxrating_data_url,
            router=self.router,
        )
        self.lxns = lxns or LxnsAdapter(
            friend_code=self.settings.lxns_friend_code,
            api_token=self.settings.lxns_api_token,
            token_type=self.settings.lxns_token_type,
            base_url=self.settings.lxns_base_url,
            router=self.router,
        )
        arcade_primary_proxy = self.settings.arcade_proxy or (
            self.router.resolved_proxy if self.settings.network_mode == "proxy_all" else None
        )
        arcade_fallback_proxy = (
            self.router.resolved_proxy
            if (
                not arcade_primary_proxy
                and self.settings.network_mode == "auto"
                and self.router.resolved_proxy is not None
            )
            else None
        )
        self.arcade_qr = arcade_qr or ArcadeQrAdapter(
            store=self.store,
            credentials_path=self.settings.data_dir / "arcade_credentials.json",
            allow_local_file=self.settings.effective_qr_allow_local_file,
            max_image_bytes=self.settings.qr_max_image_bytes,
            http_proxy=arcade_primary_proxy,
            fallback_proxy=arcade_fallback_proxy,
            ssl_context=self.router.ssl_context,
        )

        self.registry = AdapterRegistry()
        self.registry.register_catalog(self.diving_fish)
        self.registry.register_stats(self.diving_fish)
        self.registry.register_score(self.diving_fish)
        self.registry.register_tag(self.dxrating)
        self.registry.register_catalog(self.lxns)
        self.registry.register_score(self.lxns)
        self.registry.register_score(self.arcade_qr)

        self.merger = CatalogMerger(
            self.store,
            self.diving_fish,
            self.dxrating,
            lxns=self.lxns,
            enable_lxns_aliases=self.settings.enable_lxns_aliases,
            catalog_ttl_sec=self.settings.catalog_ttl_sec,
            stats_ttl_sec=self.settings.stats_ttl_sec,
            tags_ttl_sec=self.settings.tags_ttl_sec,
            aliases_ttl_sec=self.settings.aliases_ttl_sec,
        )
        self.talent_engine = TalentTreeEngine()
        self.peer_engine = PeerB50Engine(
            store=self.store,
            peer_snapshots_dir=self.settings.peer_snapshots_dir,
        )
        self.tier_engine = TierRecommenderEngine(talent_engine=self.talent_engine)
        self.cover_cache = CoverCache(
            self.settings.data_dir,
            store=self.store,
            router=self.router,
            custom_base_urls=self.settings.cover_base_urls,
        )
        self.font_manager = FontManager(
            self.settings.data_dir,
            radar_font_path=self.settings.radar_font_path,
            card_font_dir=self.settings.card_font_dir,
            auto_download_fonts=self.settings.auto_download_fonts,
            router=self.router,
        )
        self.rasterizer = SvgRasterizer()

    def _resolve_output_format(
        self,
        output_format: OutputFormat | None,
        *,
        render_chart: bool | None = None,
    ) -> OutputFormat:
        if output_format is not None:
            cleaned = output_format.strip().lower()
            if cleaned not in ("image", "text", "both"):
                raise ValueError(
                    f"Unsupported output_format {output_format!r}. Use 'image', 'text', or 'both'."
                )
            return cleaned  # type: ignore[return-value]
        if render_chart is False:
            return "text"
        return self.settings.default_output_format

    def _resolve_save_dir(self, save_to_file: bool) -> Path | None:
        if not save_to_file:
            return None
        return self.settings.output_dir or (self.settings.data_dir / "renders")

    async def _render_poster(
        self,
        svg_string: str,
        width: int,
        height: int,
        *,
        filename_stem: str,
        save_to_file: bool,
    ) -> RenderResult:
        font_files = await self.font_manager.ensure_fonts()
        return await self.rasterizer.render(
            svg_string,
            width=width,
            height=height,
            font_files=font_files,
            image_format=self.settings.image_format,
            save_to_dir=self._resolve_save_dir(save_to_file),
            filename_stem=filename_stem,
        )

    async def _prefetch_cover_uris(self, charts: Sequence[CanonicalChart]) -> dict[str, str]:
        if not charts:
            return {}
        paths_by_uid = await self.cover_cache.prefetch_covers(charts)
        return await asyncio.to_thread(load_cover_data_uris, paths_by_uid)

    def close(self) -> None:
        """Close owned SQLite resources."""
        if self._owns_store:
            self.store.close()

    async def aclose(self) -> None:
        """Close owned HTTP router and SQLite resources."""
        try:
            if self._owns_router:
                await self.router.aclose()
        finally:
            self.close()

    def _resolve_account_key(
        self,
        account: str | None = None,
        *,
        provider: str | None = None,
    ) -> str:
        stored_list = self.store.list_accounts()
        stored_by_lower = {acct.casefold(): acct for acct in stored_list}

        if account and account.strip():
            raw = account.strip()
            if ":" in raw:
                return stored_by_lower.get(raw.casefold(), raw)
            if provider:
                candidate = f"{provider}:{raw}"
                return stored_by_lower.get(candidate.casefold(), candidate)
            preferred = f"{self.settings.default_provider}:{raw}"
            if preferred.casefold() in stored_by_lower:
                return stored_by_lower[preferred.casefold()]
            for prov in self.registry.list_scores():
                candidate = f"{prov}:{raw}"
                if candidate.casefold() in stored_by_lower:
                    return stored_by_lower[candidate.casefold()]
            return preferred

        default_key = self.settings.default_account_key
        if default_key.casefold() in stored_by_lower:
            return stored_by_lower[default_key.casefold()]
        if default_key == "default" and stored_list:
            return stored_list[0]
        return default_key

    def _require_snapshot_and_charts(
        self,
        account: str | None = None,
    ) -> tuple[str, PlayerSnapshot, list[CanonicalChart]]:
        account_key = self._resolve_account_key(account)
        charts = self.store.get_charts()
        if not charts:
            raise ValueError(
                "本地曲库为空，请先调用 `sync_player_data` 拉取曲库、拟合定数与成绩数据。"
            )
        snapshot = self.store.load_player_snapshot(account_key)
        if snapshot is None:
            available = self.store.list_accounts()
            hint = f" 已缓存账号：{', '.join(available)}。" if available else ""
            raise ValueError(
                f"未找到账号 `{account_key}` 的本地成绩快照。请先调用 `sync_player_data` 同步成绩。{hint}"
            )
        return account_key, snapshot, charts

    # ------------------------------------------------------------------
    # Tool 1: Personal Talent Tree (+ Radar PNG/SVG)
    # ------------------------------------------------------------------

    def get_player_talent_tree(
        self,
        *,
        account: str | None = None,
        render_chart: bool = True,
    ) -> tuple[str, TalentTreeReport, tuple[bytes, str] | None]:
        """Compute 7-axis talent tree report and optionally render radar PNG/SVG."""
        _account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        profile = self.talent_engine.build_profile(snapshot, charts)
        report = profile.report

        image_payload: tuple[bytes, str] | None = None
        if render_chart:
            image_payload = render_talent_radar(
                report,
                font_path=self.settings.radar_font_path,
            )

        md = _format_talent_tree_markdown(report, is_full_records=snapshot.is_full_records)
        return md, report, image_payload

    async def get_player_talent_tree_async(
        self,
        *,
        account: str | None = None,
        output_format: OutputFormat | None = None,
        render_chart: bool | None = None,
        save_to_file: bool = False,
    ) -> tuple[str, dict[str, Any], RenderResult | None]:
        """Compute 7-axis talent tree report, structured payload, and optional visual poster."""
        resolved_format = self._resolve_output_format(output_format, render_chart=render_chart)
        account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        profile = self.talent_engine.build_profile(snapshot, charts)
        report = profile.report

        charts_by_uid = {c.chart_uid: c for c in charts}
        rep_charts, rep_items = _select_representative_charts(snapshot, charts_by_uid, limit=3)

        render_result: RenderResult | None = None
        if resolved_format in ("image", "both"):
            covers = await self._prefetch_cover_uris(rep_charts)
            svg_string, width, height = build_talent_card_svg(
                report,
                is_full_records=snapshot.is_full_records,
                representative_charts=rep_items,
                covers=covers,
                display_name=snapshot.display_name,
            )
            render_result = await self._render_poster(
                svg_string,
                width,
                height,
                filename_stem=f"talent_{account_key}",
                save_to_file=save_to_file,
            )

        saved_path = render_result.saved_path if render_result is not None else None
        if resolved_format == "image":
            text = _format_talent_tree_summary(
                report,
                is_full_records=snapshot.is_full_records,
                saved_path=saved_path,
            )
        else:
            text = _append_saved_path(
                _format_talent_tree_markdown(report, is_full_records=snapshot.is_full_records),
                saved_path,
            )
        structured = _build_talent_structured(
            report,
            snapshot,
            rep_items,
            output_format=resolved_format,
            saved_path=saved_path,
        )
        return text, structured, render_result

    # ------------------------------------------------------------------
    # Tool 2: Peer B50 Reference
    # ------------------------------------------------------------------

    def get_peer_b50_reference(
        self,
        *,
        target_rating_bucket: str | None = None,
        pool: Literal["all", "b15", "b35"] = "all",
        top_n: int = 20,
        account: str | None = None,
    ) -> tuple[str, PeerB50Report]:
        """Generate independent high-frequency peer B35/B15 reference list."""
        _account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        report = self.peer_engine.get_peer_b50_reference(
            snapshot,
            charts,
            target_rating_bucket=target_rating_bucket,
            pool=pool,
            top_n=max(1, int(top_n)),
        )
        md = _format_peer_b50_markdown(report)
        return md, report

    async def get_peer_b50_reference_async(
        self,
        *,
        target_rating_bucket: str | None = None,
        pool: Literal["all", "b15", "b35"] = "all",
        top_n: int = 20,
        account: str | None = None,
        output_format: OutputFormat | None = None,
        save_to_file: bool = False,
    ) -> tuple[str, dict[str, Any], RenderResult | None]:
        """Generate peer B50 reference, structured payload, and optional dual-grid poster."""
        resolved_format = self._resolve_output_format(output_format)
        _account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        report = self.peer_engine.get_peer_b50_reference(
            snapshot,
            charts,
            target_rating_bucket=target_rating_bucket,
            pool=pool,
            top_n=max(1, int(top_n)),
        )

        render_result: RenderResult | None = None
        if resolved_format in ("image", "both"):
            charts_by_uid = {c.chart_uid: c for c in charts}
            visible_charts = [
                charts_by_uid[e.chart_uid]
                for e in (*report.b35_entries, *report.b15_entries)
                if e.chart_uid in charts_by_uid
            ]
            covers = await self._prefetch_cover_uris(visible_charts)
            svg_string, width, height = build_peer_b50_card_svg(
                report,
                snapshot=snapshot,
                covers=covers,
            )
            render_result = await self._render_poster(
                svg_string,
                width,
                height,
                filename_stem=f"peer_b50_{report.target_bucket}",
                save_to_file=save_to_file,
            )

        saved_path = render_result.saved_path if render_result is not None else None
        if resolved_format == "image":
            text = _format_peer_b50_summary(report, saved_path=saved_path)
        else:
            text = _append_saved_path(_format_peer_b50_markdown(report), saved_path)
        structured = _build_peer_b50_structured(
            report,
            output_format=resolved_format,
            saved_path=saved_path,
        )
        return text, structured, render_result

    # ------------------------------------------------------------------
    # Tool 3: Per-0.1-ds Tiered Recommender
    # ------------------------------------------------------------------

    def recommend_by_ds_tiers(
        self,
        *,
        strategy: Literal["auto", "custom"] = "auto",
        target_rating: int | None = None,
        aggression: AggressionLevel = "balanced",
        ds_min: float | None = None,
        ds_max: float | None = None,
        pool: PoolType = "auto",
        focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all",
        per_tier_limit: int = 5,
        recall_size: int = 15,
        min_gain: int = 1,
        include_tags: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        account: str | None = None,
    ) -> tuple[str, TierRecommendationReport]:
        """Run independent per-0.1-`ds`-tier two-stage recall & rerank recommender."""
        account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        profile = self.talent_engine.build_profile(snapshot, charts)
        prefs = self.store.get_user_prefs(account_key)
        peer_freq_map = self.peer_engine.get_peer_freq_map(snapshot.total_rating, charts)

        report = self.tier_engine.recommend(
            snapshot,
            charts,
            profile=profile,
            prefs=prefs,
            peer_freq_map=peer_freq_map or None,
            strategy=strategy,
            target_rating=target_rating,
            aggression=aggression,
            ds_min=ds_min,
            ds_max=ds_max,
            pool=pool,
            focus=focus,
            recall_size=max(1, int(recall_size)),
            per_tier_limit=max(1, int(per_tier_limit)),
            min_gain=max(0, int(min_gain)),
            include_tags=include_tags,
            exclude_tags=exclude_tags,
        )
        md = format_tier_report_markdown(report)
        return md, report

    async def recommend_by_ds_tiers_async(
        self,
        *,
        strategy: Literal["auto", "custom"] = "auto",
        target_rating: int | None = None,
        aggression: AggressionLevel = "balanced",
        ds_min: float | None = None,
        ds_max: float | None = None,
        pool: PoolType = "auto",
        focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all",
        per_tier_limit: int = 5,
        recall_size: int = 15,
        min_gain: int = 1,
        include_tags: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
        account: str | None = None,
        output_format: OutputFormat | None = None,
        max_tiers: int = 5,
        save_to_file: bool = False,
    ) -> tuple[str, dict[str, Any], RenderResult | None]:
        """Run tiered recommender, returning text/summary, structured payload, and optional poster."""
        resolved_format = self._resolve_output_format(output_format)
        bounded_max_tiers = max(1, int(max_tiers))
        account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        profile = self.talent_engine.build_profile(snapshot, charts)
        prefs = self.store.get_user_prefs(account_key)
        peer_freq_map = self.peer_engine.get_peer_freq_map(snapshot.total_rating, charts)

        report = self.tier_engine.recommend(
            snapshot,
            charts,
            profile=profile,
            prefs=prefs,
            peer_freq_map=peer_freq_map or None,
            strategy=strategy,
            target_rating=target_rating,
            aggression=aggression,
            ds_min=ds_min,
            ds_max=ds_max,
            pool=pool,
            focus=focus,
            recall_size=max(1, int(recall_size)),
            per_tier_limit=max(1, int(per_tier_limit)),
            min_gain=max(0, int(min_gain)),
            include_tags=include_tags,
            exclude_tags=exclude_tags,
        )

        render_result: RenderResult | None = None
        if resolved_format in ("image", "both"):
            charts_by_uid = {c.chart_uid: c for c in charts}
            visible_charts = [
                charts_by_uid[rec.chart_uid]
                for tier in report.tiers[:bounded_max_tiers]
                for rec in tier.recommendations
                if rec.chart_uid in charts_by_uid
            ]
            covers = await self._prefetch_cover_uris(visible_charts)
            svg_string, width, height = build_tier_card_svg(
                report,
                covers=covers,
                max_tiers=bounded_max_tiers,
                display_name=snapshot.display_name,
            )
            render_result = await self._render_poster(
                svg_string,
                width,
                height,
                filename_stem=f"tiers_{account_key}",
                save_to_file=save_to_file,
            )

        saved_path = render_result.saved_path if render_result is not None else None
        if resolved_format == "image":
            text = _format_tier_summary(
                report,
                max_tiers=bounded_max_tiers,
                saved_path=saved_path,
            )
        else:
            text = _append_saved_path(format_tier_report_markdown(report), saved_path)
        structured = _build_tier_structured(
            report,
            output_format=resolved_format,
            saved_path=saved_path,
        )
        return text, structured, render_result

    # ------------------------------------------------------------------
    # Tool 4: Single-Chart Deep Fit Explanation
    # ------------------------------------------------------------------

    def explain_chart_fit(
        self,
        song_query: str,
        *,
        difficulty: str | int | None = None,
        account: str | None = None,
    ) -> tuple[str, ChartFitReport]:
        """Produce deep single-chart fit diagnostics (`ds`, `fit_diff`, `personal_diff`, gains)."""
        _account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        level_index = parse_difficulty(difficulty)
        matches = self.store.search_charts(song_query, level_index=level_index, limit=10)
        if not matches and level_index is not None:
            # Check whether the song exists on other difficulties to give a helpful hint.
            other_matches = self.store.search_charts(song_query, level_index=None, limit=5)
            if other_matches:
                avail = ", ".join(
                    f"{DIFFICULTY_NAMES.get(c.level_index, c.level_index)} ({c.chart_type.upper()})"
                    for c in other_matches
                )
                raise ValueError(
                    f"找到曲目 `{other_matches[0].title}`，但没有指定难度 `{difficulty}`。可选难度：{avail}"
                )
        if not matches:
            raise ValueError(f"未在本地曲库中找到匹配 `{song_query}` 的谱面。")

        # Prefer Master (3) / highest standard difficulty when query is ambiguous without difficulty.
        selected = matches[0]
        alternatives = matches[1:]
        profile = self.talent_engine.build_profile(snapshot, charts)
        report = self.talent_engine.explain_chart_fit(selected, snapshot, profile)
        md = _format_chart_fit_markdown(report, alternatives=alternatives)
        return md, report

    async def explain_chart_fit_async(
        self,
        song_query: str,
        *,
        difficulty: str | int | None = None,
        account: str | None = None,
        output_format: OutputFormat | None = None,
        save_to_file: bool = False,
    ) -> tuple[str, dict[str, Any], RenderResult | None]:
        """Produce single-chart deep fit diagnostics, structured payload, and optional share card."""
        resolved_format = self._resolve_output_format(output_format)
        _account_key, snapshot, charts = self._require_snapshot_and_charts(account)
        level_index = parse_difficulty(difficulty)
        matches = self.store.search_charts(song_query, level_index=level_index, limit=10)
        if not matches and level_index is not None:
            other_matches = self.store.search_charts(song_query, level_index=None, limit=5)
            if other_matches:
                avail = ", ".join(
                    f"{DIFFICULTY_NAMES.get(c.level_index, c.level_index)} ({c.chart_type.upper()})"
                    for c in other_matches
                )
                raise ValueError(
                    f"找到曲目 `{other_matches[0].title}`，但没有指定难度 `{difficulty}`。可选难度：{avail}"
                )
        if not matches:
            raise ValueError(f"未在本地曲库中找到匹配 `{song_query}` 的谱面。")

        selected = matches[0]
        alternatives = matches[1:]
        profile = self.talent_engine.build_profile(snapshot, charts)
        report = self.talent_engine.explain_chart_fit(selected, snapshot, profile)

        render_result: RenderResult | None = None
        if resolved_format in ("image", "both"):
            covers = await self._prefetch_cover_uris([selected])
            svg_string, width, height = build_chart_fit_card_svg(
                report,
                snapshot=snapshot,
                cover_href=covers.get(selected.chart_uid),
            )
            render_result = await self._render_poster(
                svg_string,
                width,
                height,
                filename_stem=f"chart_fit_{selected.chart_uid}",
                save_to_file=save_to_file,
            )

        saved_path = render_result.saved_path if render_result is not None else None
        if resolved_format == "image":
            text = _format_chart_fit_summary(report, saved_path=saved_path)
        else:
            text = _append_saved_path(
                _format_chart_fit_markdown(report, alternatives=alternatives),
                saved_path,
            )
        structured = _build_chart_fit_structured(
            report,
            account_key=_account_key,
            alternatives=alternatives,
            output_format=resolved_format,
            saved_path=saved_path,
        )
        return text, structured, render_result

    # ------------------------------------------------------------------
    # Tool 5: Sync Player Data (+ Catalog Cache Refresh)
    # ------------------------------------------------------------------

    async def sync_player_data(
        self,
        *,
        provider: Literal["diving_fish", "lxns", "arcade_qr"] | None = None,
        account: str | None = None,
        qr_payload: str | None = None,
        force_refresh_catalog: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """Refresh catalog cache if needed, fetch latest player snapshot, and persist offline."""
        catalog_result: CatalogSyncResult = await self.merger.sync(force_refresh=force_refresh_catalog)
        charts = self.store.get_charts()
        source_index = build_source_id_index(charts)

        resolved_provider: str
        if provider is not None:
            resolved_provider = provider
        elif qr_payload is not None and qr_payload.strip():
            resolved_provider = "arcade_qr"
        else:
            resolved_provider = self.settings.default_provider

        adapter = self.registry.get_score(resolved_provider)
        fetch_kwargs: dict[str, Any] = {
            "charts_by_source_id": source_index,
            "qr_payload": qr_payload,
        }

        snapshot = await adapter.fetch_player_snapshot(account, **fetch_kwargs)
        saved_count = self.store.save_player_snapshot(snapshot, replace=True)

        result_payload: dict[str, Any] = {
            "provider": resolved_provider,
            "account_key": snapshot.account_key,
            "display_name": snapshot.display_name,
            "total_rating": snapshot.total_rating,
            "b35_rating": snapshot.b35_rating,
            "b15_rating": snapshot.b15_rating,
            "b35_floor": snapshot.b35_floor,
            "b15_floor": snapshot.b15_floor,
            "scores_saved": saved_count,
            "is_full_records": snapshot.is_full_records,
            "synced_at": snapshot.synced_at.isoformat(),
            "catalog": catalog_result.model_dump(mode="json"),
        }

        catalog_parts = [
            f"曲库 `{catalog_result.catalog_status}`",
            f"统计 `{catalog_result.stats_status}`",
            f"Tag `{catalog_result.tags_status}`",
        ]
        if catalog_result.aliases_status != "skipped":
            catalog_parts.append(f"别名 `{catalog_result.aliases_status}`")
        removed_note = (
            f" ｜ 下架清理 `{catalog_result.removed_charts_count}` 张"
            if catalog_result.removed_charts_count > 0
            else ""
        )
        lines = [
            f"### 同步完成 · `{snapshot.account_key}`",
            (
                f"- **成绩来源**：`{resolved_provider}`"
                f"（{'全量历史记录' if snapshot.is_full_records else '公开 B50'}）"
                f" ｜ 保存 **`{saved_count}`** 条成绩至本地 SQLite"
            ),
            (
                f"- **Rating**：**`{snapshot.total_rating}`**"
                f"（B35 `{snapshot.b35_rating}` / 地板 `{snapshot.b35_floor}`"
                f" ｜ B15 `{snapshot.b15_rating}` / 地板 `{snapshot.b15_floor}`）"
            ),
            (
                f"- **曲库底座**：共 `{catalog_result.total_charts}` 张谱面"
                f"（{' / '.join(catalog_parts)}，Tag 覆盖率 `{catalog_result.tag_match_rate:.1%}`）{removed_note}"
            ),
        ]
        for warning in (
            catalog_result.stats_warning,
            catalog_result.tags_warning,
            catalog_result.aliases_warning,
        ):
            if warning:
                lines.append(f"> ⚠️ {warning}")
        return "\n".join(lines), result_payload

    # ------------------------------------------------------------------
    # Tool 6: Manage Peer Group (L2)
    # ------------------------------------------------------------------

    async def manage_peer_group(
        self,
        *,
        action: Literal["list", "add", "remove", "refresh"],
        account: str | None = None,
        provider: Literal["diving_fish", "lxns"] = "diving_fish",
        peer_id: str | None = None,
        note: str | None = None,
        refresh_after_add: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """List, add, remove, or refresh L2 public peer group members."""
        act = action.strip().lower()
        prov = provider.strip().lower()
        if prov not in ("diving_fish", "lxns"):
            raise ValueError(f"Unsupported peer provider {provider!r}. Use 'diving_fish' or 'lxns'.")

        if act == "list":
            peers = self.store.list_peers()
            res: dict[str, Any] = {
                "action": act,
                "peers": [p.model_dump(mode="json") for p in peers],
            }
            if not peers:
                return "### L2 标杆玩家列表\n当前尚未添加任何标杆玩家（同分段参考会自动使用 L3 快照或 L1 全网数据兜底）。", res
            lines = [f"### L2 标杆玩家列表（共 `{len(peers)}` 人）"]
            for p in peers:
                rating_str = f"Rating `{p.last_rating}`" if p.last_rating is not None else "未同步成绩"
                note_str = f" ｜ 备注：{p.note}" if p.note else ""
                lines.append(f"- `{p.peer_id}`（{p.provider} / `{p.account}`）— {rating_str}{note_str}")
            return "\n".join(lines), res

        if act == "add":
            peer_account = (account or "").strip()
            if not peer_account:
                raise ValueError(
                    "`add` 需要提供 `account`（水鱼用户名或落雪好友码）。"
                )
            resolved_peer_id = (peer_id or f"{prov}:{peer_account}").strip()
            cleaned_note = (note or "").strip()
            member = PeerGroupMember(
                peer_id=resolved_peer_id,
                provider=prov,
                account=peer_account,
                note=cleaned_note,
            )
            self.store.add_peer(member)
            res = {"action": act, "peer": member.model_dump(mode="json")}
            lines = [f"已添加 L2 标杆玩家：`{resolved_peer_id}`（{prov}）" + (f" — {cleaned_note}" if cleaned_note else "")]
            if refresh_after_add:
                refresh_md, refresh_res = await self._refresh_peers(target_peer_id=resolved_peer_id)
                res["refresh"] = refresh_res
                lines.append(refresh_md)
            return "\n".join(lines), res

        if act == "remove":
            resolved_peer_id = (peer_id or "").strip()
            if not resolved_peer_id and account and account.strip():
                resolved_peer_id = f"{prov}:{account.strip()}"
            if not resolved_peer_id:
                raise ValueError("`remove` 需要提供 `peer_id`（或 `provider` + `account`）。")
            removed = self.store.remove_peer(resolved_peer_id)
            res = {"action": act, "peer_id": resolved_peer_id, "removed": removed}
            msg = f"已移除标杆玩家：`{resolved_peer_id}`" if removed else f"未找到标杆玩家：`{resolved_peer_id}`"
            return msg, res

        if act == "refresh":
            target = (peer_id or "").strip() or None
            if target is None and account and account.strip():
                target = f"{prov}:{account.strip()}"
            return await self._refresh_peers(target_peer_id=target)

        raise ValueError(
            f"Unsupported manage_peer_group action {action!r}. Valid actions: list, add, remove, refresh."
        )

    # ------------------------------------------------------------------
    # Tool 7: Manage Blacklist (Charts & DXRating Tags)
    # ------------------------------------------------------------------

    def manage_blacklist(
        self,
        *,
        action: Literal["list", "block_chart", "unblock_chart", "block_tag", "unblock_tag"],
        chart_uids: list[str] | None = None,
        song_query: str | None = None,
        difficulty: str | int | None = None,
        tags: list[str] | None = None,
        account: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """List, block, or unblock charts and DXRating tags for an account."""
        act = action.strip().lower()
        account_key = self._resolve_account_key(account)
        prefs = self.store.get_user_prefs(account_key)

        if act == "list":
            available_tags = self.store.list_available_tags()
            res: dict[str, Any] = {
                "action": act,
                "account_key": account_key,
                "blocked_charts": list(prefs.blocked_charts),
                "blocked_tags": list(prefs.blocked_tags),
                "available_tags": available_tags,
            }
            charts_text = "、".join(f"`{uid}`" for uid in prefs.blocked_charts) if prefs.blocked_charts else "无"
            tags_text = "、".join(f"`{tag}`" for tag in prefs.blocked_tags) if prefs.blocked_tags else "无"
            lines = [
                f"### 黑名单概览 · `{account_key}`",
                f"- **拉黑谱面（`{len(prefs.blocked_charts)}`）**：{charts_text}",
                f"- **拉黑标签（`{len(prefs.blocked_tags)}`）**：{tags_text}",
            ]
            if available_tags:
                avail_text = "、".join(f"`{tag}`" for tag in available_tags)
                lines.append(f"- **当前曲库可用标签（`{len(available_tags)}`）**：{avail_text}")
            return "\n".join(lines), res

        if act in ("block_chart", "unblock_chart"):
            targets = _normalize_str_list(chart_uids)
            if song_query and song_query.strip():
                level = parse_difficulty(difficulty)
                found = self.store.search_charts(song_query.strip(), level_index=level, limit=1)
                if not found:
                    raise ValueError(f"未找到可操作的谱面：`{song_query}`")
                if found[0].chart_uid not in targets:
                    targets.append(found[0].chart_uid)
            if not targets:
                raise ValueError(f"`{act}` 需要提供 `chart_uids` 或 `song_query`。")
            current = list(prefs.blocked_charts)
            if act == "block_chart":
                for uid in targets:
                    if uid not in current:
                        current.append(uid)
                msg = f"已为 `{account_key}` 拉黑谱面：{', '.join(f'`{u}`' for u in targets)}"
            else:
                target_set = set(targets)
                current = [c for c in current if c not in target_set]
                msg = f"已为 `{account_key}` 取消拉黑谱面：{', '.join(f'`{u}`' for u in targets)}"
            prefs = prefs.model_copy(update={"blocked_charts": current})
            self.store.save_user_prefs(prefs)
            res = {"action": act, "account_key": account_key, "blocked_charts": current}
            return msg, res

        if act in ("block_tag", "unblock_tag"):
            targets = _normalize_str_list(tags)
            if not targets:
                raise ValueError(f"`{act}` 需要提供非空的 `tags` 列表。")
            current = list(prefs.blocked_tags)
            if act == "block_tag":
                for tag in targets:
                    if tag not in current:
                        current.append(tag)
                msg = f"已为 `{account_key}` 拉黑标签：{', '.join(f'`{t}`' for t in targets)}"
            else:
                target_set = set(targets)
                current = [t for t in current if t not in target_set]
                msg = f"已为 `{account_key}` 取消拉黑标签：{', '.join(f'`{t}`' for t in targets)}"
            prefs = prefs.model_copy(update={"blocked_tags": current})
            self.store.save_user_prefs(prefs)
            res = {"action": act, "account_key": account_key, "blocked_tags": current}
            return msg, res

        raise ValueError(
            f"Unsupported manage_blacklist action {action!r}. "
            "Valid actions: list, block_chart, unblock_chart, block_tag, unblock_tag."
        )

    # ------------------------------------------------------------------
    # Tool 8: Manage Playlists (Arcade Push Checklists)
    # ------------------------------------------------------------------

    def manage_playlists(
        self,
        *,
        action: Literal["list", "save", "update_status", "delete"],
        playlist_id: str | None = None,
        name: str | None = None,
        chart_uids: list[str] | None = None,
        chart_uid: str | None = None,
        status: str | None = None,
        statuses: dict[str, str] | None = None,
        account: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """List, save, update completion status, or delete arcade push playlists."""
        act = action.strip().lower()
        account_key = self._resolve_account_key(account)

        if act == "list":
            playlists = self.store.list_playlists(account_key)
            res: dict[str, Any] = {
                "action": act,
                "account_key": account_key,
                "playlists": [pl.model_dump(mode="json") for pl in playlists],
            }
            if not playlists:
                return f"### 机厅待推歌单 · `{account_key}`\n当前还没有保存任何歌单。", res
            lines = [f"### 机厅待推歌单 · `{account_key}`（共 `{len(playlists)}` 个）"]
            for pl in playlists:
                done_cnt = sum(1 for v in pl.status.values() if v.lower() in ("done", "completed", "已打", "已完成"))
                lines.append(
                    f"- **{pl.name}**（ID `{pl.id}`）— 共 `{len(pl.chart_uids)}` 首，已完成 `{done_cnt}` 首"
                )
                if pl.chart_uids:
                    detail = "、".join(
                        f"`{uid}`({pl.status.get(uid, 'todo')})" for uid in pl.chart_uids
                    )
                    lines.append(f"  - {detail}")
            return "\n".join(lines), res

        if act == "save":
            cleaned_name = (name or "").strip()
            if not cleaned_name:
                raise ValueError("`save` 需要提供歌单名称 `name`。")
            uids = _normalize_str_list(chart_uids)
            resolved_id = (playlist_id or "").strip() or uuid.uuid4().hex[:8]
            status_map = {uid: "todo" for uid in uids}
            if statuses:
                for k, v in statuses.items():
                    key = str(k).strip()
                    if key:
                        status_map[key] = str(v).strip()
            elif chart_uid and status is not None:
                status_map[chart_uid.strip()] = status.strip()
            playlist = Playlist(
                id=resolved_id,
                account_key=account_key,
                name=cleaned_name,
                chart_uids=uids,
                status=status_map,
                created_at=datetime.now(timezone.utc),
            )
            self.store.save_playlist(playlist)
            res = {"action": act, "playlist": playlist.model_dump(mode="json")}
            msg = f"已保存歌单 **{cleaned_name}**（ID `{resolved_id}`，共 `{len(uids)}` 首）"
            return msg, res

        if act == "update_status":
            resolved_id = (playlist_id or "").strip()
            if not resolved_id:
                raise ValueError("`update_status` 需要提供 `playlist_id`。")
            playlist = self.store.get_playlist(resolved_id)
            if playlist is None:
                raise ValueError(f"未找到歌单 `{resolved_id}`。")
            updated_status = dict(playlist.status)
            if statuses:
                for k, v in statuses.items():
                    updated_status[str(k).strip()] = str(v).strip()
            elif chart_uid and chart_uid.strip() and status is not None:
                updated_status[chart_uid.strip()] = status.strip()
            else:
                raise ValueError(
                    "`update_status` 需要提供 (`chart_uid` + `status`) 或 `statuses` 字典。"
                )
            updated = playlist.model_copy(update={"status": updated_status})
            self.store.save_playlist(updated)
            res = {"action": act, "playlist": updated.model_dump(mode="json")}
            changed = (
                f"`{chart_uid.strip()}` → `{status.strip()}`"
                if chart_uid and chart_uid.strip() and status is not None and not statuses
                else f"更新 `{len(statuses or {})}` 项"
            )
            msg = f"已更新歌单 **{updated.name}**（ID `{resolved_id}`）的打卡状态（{changed}）。"
            return msg, res

        if act == "delete":
            resolved_id = (playlist_id or "").strip()
            if not resolved_id:
                raise ValueError("`delete` 需要提供 `playlist_id`。")
            deleted = self.store.delete_playlist(resolved_id)
            res = {"action": act, "playlist_id": resolved_id, "deleted": deleted}
            msg = f"已删除歌单 `{resolved_id}`。" if deleted else f"未找到歌单 `{resolved_id}`。"
            return msg, res

        raise ValueError(
            f"Unsupported manage_playlists action {action!r}. "
            "Valid actions: list, save, update_status, delete."
        )

    async def _refresh_peers(
        self,
        *,
        target_peer_id: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        peers = self.store.list_peers()
        if target_peer_id is not None:
            peers = [p for p in peers if p.peer_id == target_peer_id]
            if not peers:
                raise ValueError(f"未找到标杆玩家 `{target_peer_id}`。")

        charts = self.store.get_charts()
        source_index = build_source_id_index(charts)
        refreshed: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        semaphore = asyncio.Semaphore(4)

        async def _refresh_one(peer: PeerGroupMember) -> tuple[bool, dict[str, Any]]:
            async with semaphore:
                try:
                    adapter = self.registry.get_score(peer.provider)
                    snap = await adapter.fetch_peer_bests(
                        peer.account,
                        charts_by_source_id=source_index,
                    )
                    b50_scores = [s for s in snap.scores if s.in_b50] or snap.scores
                    count = self.store.save_peer_bests(
                        peer.peer_id,
                        b50_scores,
                        last_rating=snap.total_rating,
                    )
                    return True, {
                        "peer_id": peer.peer_id,
                        "provider": peer.provider,
                        "last_rating": snap.total_rating,
                        "scores_saved": count,
                    }
                except Exception as exc:  # noqa: BLE001 - continue refreshing remaining peers
                    return False, {"peer_id": peer.peer_id, "error": str(exc)}

        if peers:
            outcomes = await asyncio.gather(*(_refresh_one(peer) for peer in peers))
            for ok, payload in outcomes:
                if ok:
                    refreshed.append(payload)
                else:
                    errors.append(payload)

        lines = [
            f"已刷新 L2 标杆玩家：成功 **`{len(refreshed)}`** / 共 `{len(peers)}` 人"
            + (f"，失败 `{len(errors)}` 人" if errors else "")
        ]
        for item in refreshed:
            lines.append(f"- ✅ `{item['peer_id']}` — Rating `{item['last_rating']}`（{item['scores_saved']} 首）")
        for err in errors:
            lines.append(f"- ❌ `{err['peer_id']}` — {err['error']}")

        res = {
            "action": "refresh_peers",
            "total": len(peers),
            "refreshed": refreshed,
            "errors": errors,
        }
        return "\n".join(lines), res


def _normalize_str_list(items: Sequence[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    if not items:
        return result
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


__all__ = [
    "OutputFormat",
    "RecommenderService",
    "parse_difficulty",
]
