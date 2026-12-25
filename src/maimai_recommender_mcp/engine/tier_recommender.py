"""Independent Big Feature #3: Per-0.1-`ds`-tier two-stage recall & rerank recommender.

Zero black-box linear weights:
1. Step-ladder (`auto`) or explicit (`custom`) `ds` range selection.
2. Independent 3-step pipeline inside EACH 0.1 official `ds` tier:
   a) Filter: exclude utage, blacklists, low `cnt`; require unplayed OR net official gain >= `min_gain`.
   b) L1 Recall: sort desc by `sssp_rate` (tie-break `sss_rate`, `cnt`), take top `recall_size`,
      boosting/annotating L2/L3 peer high-frequency hits when available.
   c) Personal Re-rank: sort recalled pool asc by `personal_diff` (strengths float up, weaknesses sink),
      returning top `per_tier_limit`.
3. Official `ds` ONLY is used for `SS+ / SSS / SSS+` exact net Rating gains.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import median
from typing import Literal

from maimai_recommender_mcp.data.rating import (
    B15_SIZE,
    B35_SIZE,
    B50_SIZE,
    EXTENDED_RATING_TARGETS,
    MAX_DS,
    SSSP_MULTIPLIER,
    SSS_MULTIPLIER,
    calc_target_gains,
)
from maimai_recommender_mcp.engine.peer_b50 import PeerFreqItem
from maimai_recommender_mcp.engine.talent_tree import (
    PlayerTalentProfile,
    TalentTreeEngine,
    format_slot_fill_notice,
    is_utage_chart,
    split_b50_scores,
)
from maimai_recommender_mcp.schema import (
    AggressionLevel,
    CanonicalChart,
    DIFFICULTY_NAMES,
    DsTierGroup,
    PlayerSnapshot,
    PoolType,
    TierChartRecommendation,
    TierRecommendationReport,
    TierRole,
    UserPrefs,
)

# Smooth piecewise-linear anchors eliminating single-point discontinuities (R-06).
_STAGE_STEP_ANCHORS: tuple[tuple[float, float], ...] = (
    (10000.0, 1000.0),
    (12000.0, 800.0),
    (14000.0, 500.0),
    (15000.0, 300.0),
    (15500.0, 250.0),
)
_LOW_BONUS_ANCHORS: tuple[tuple[float, float], ...] = (
    (10000.0, 0.2),
    (12000.0, 0.1),
    (13000.0, 0.0),
)

_S_PLUS_BUCKET_IDX = 9   # Diving-Fish dist index 9 == S+ (98.0%)
_SS_BUCKET_IDX = 10      # Diving-Fish dist index 10 == SS (99.0%)


def _lerp_anchors(x: float, anchors: Sequence[tuple[float, float]]) -> float:
    """Continuous clamped piecewise-linear interpolation over ascending `(x, y)` anchors."""
    if not anchors:
        return 0.0
    if x <= anchors[0][0]:
        return anchors[0][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:], strict=False):
        if x <= x1:
            t = (x - x0) / (x1 - x0) if x1 > x0 else 0.0
            return y0 + (y1 - y0) * t
    return anchors[-1][1]

_AGGRESSION_OFFSETS: dict[AggressionLevel, tuple[float, float, float]] = {
    # (delta_low below d_top15, delta_top above d_top15, delta_floor above floor SSS+)
    "conservative": (0.5, 0.2, 0.4),
    "balanced": (0.2, 0.6, 0.8),
    "aggressive": (0.0, 0.9, 1.1),
}

_ROLE_LABELS: dict[TierRole, str] = {
    "safe": "稳妥吃分档",
    "core": "主力推分档",
    "stretch": "小越级冲刺档",
}


def _round_01(value: float) -> float:
    return round(round(value * 10.0) / 10.0, 1)


def _floor_01(value: float) -> float:
    return round(math.floor(value * 10.0 + 1e-9) / 10.0, 1)


def _ds_tiers_desc(ds_min: float, ds_max: float) -> list[float]:
    low_int = int(round(_round_01(ds_min) * 10))
    high_int = int(round(_round_01(ds_max) * 10))
    if high_int < low_int:
        return []
    return [round(t / 10.0, 1) for t in range(high_int, low_int - 1, -1)]


class TierRecommenderEngine:
    """Two-stage recall & `personal_diff` rerank recommender operating per 0.1 `ds` tier."""

    def __init__(self, talent_engine: TalentTreeEngine | None = None) -> None:
        self.talent_engine = talent_engine or TalentTreeEngine()

    def compute_step_ladder(
        self,
        *,
        current_rating: int,
        floor_rating: int,
        d_top15: float,
        target_rating: int | None = None,
        aggression: AggressionLevel = "balanced",
        focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all",
    ) -> tuple[int, int, str | None, float, float]:
        """Decompose distant goals into a humanized stage milestone & dual-anchor `[ds_low, ds_high]`.

        Returns `(goal_rating, stage_target_rating, stage_notice, ds_low, ds_high)`.
        """
        if target_rating is None:
            goal_rating = ((current_rating // 500) + 1) * 500
        else:
            goal_rating = int(target_rating)

        gap = goal_rating - current_rating
        stage_notice: str | None = None
        if gap <= 0:
            stage_target = goal_rating
            stage_notice = (
                f"当前 Rating {current_rating} 已达到或超过目标 {goal_rating}，"
                "推荐按当前水平稳步抬高地板并冲刺更高定数。"
            )
        else:
            stage_step = max(200, int(round(_lerp_anchors(float(current_rating), _STAGE_STEP_ANCHORS))))
            if gap <= stage_step + 200:
                stage_target = goal_rating
            else:
                stage_target = min(goal_rating, current_rating + stage_step)
                stage_notice = (
                    f"当前 {current_rating} 距离终极目标 {goal_rating} 跨度较大（差 {gap} 分），"
                    f"已为你拆解近期阶段目标：{stage_target}（+{stage_target - current_rating} 分）。"
                )

        # Effective top-15 anchor fallback when player snapshot has sparse chart metadata.
        effective_top15 = (
            d_top15
            if d_top15 > 0
            else round((max(current_rating, 1000) / float(B50_SIZE)) / 22.0 + 1.4, 2)
        )
        d_floor_sssp = (floor_rating / SSSP_MULTIPLIER) if floor_rating > 0 else (effective_top15 - 1.2)
        d_floor_min_gain = ((floor_rating + 1) / SSSP_MULTIPLIER) if floor_rating > 0 else (effective_top15 - 1.1)

        delta_low, delta_top, delta_floor = _AGGRESSION_OFFSETS.get(
            aggression, _AGGRESSION_OFFSETS["balanced"]
        )
        # Smooth low-rating stretch adjustment (eliminates the 12000 vs 12001 jump).
        low_bonus = _lerp_anchors(float(current_rating), _LOW_BONUS_ANCHORS)
        delta_top += low_bonus
        delta_low = max(0.0, delta_low - low_bonus * 0.5)

        # Goal ceiling: strictly capped below target_rating's required SSS `ds`.
        d_goal_sss = _floor_01((max(goal_rating, current_rating + 100) / float(B50_SIZE)) / SSS_MULTIPLIER)

        raw_low = max(d_floor_min_gain, effective_top15 - delta_low)
        raw_high = max(d_floor_sssp + delta_floor, effective_top15 + delta_top)

        if focus == "stretch":
            raw_low += 0.3
            raw_high += 0.3
            d_goal_cap = min(MAX_DS, d_goal_sss + 0.3)
        else:
            d_goal_cap = min(MAX_DS, d_goal_sss)

        ds_high = _round_01(min(d_goal_cap, raw_high))
        ds_low = _round_01(max(1.0, min(raw_low, ds_high)))

        return goal_rating, stage_target, stage_notice, ds_low, ds_high

    def _assign_tier_role(
        self,
        tier_ds: float,
        ds_low: float,
        ds_high: float,
        d_top15: float,
    ) -> TierRole:
        if d_top15 > 0:
            if tier_ds <= d_top15 - 0.1:
                return "safe"
            if tier_ds >= d_top15 + 0.3:
                return "stretch"
            return "core"
        span = ds_high - ds_low
        if span <= 0.1:
            return "core"
        rel = (tier_ds - ds_low) / span
        if rel < 0.34:
            return "safe"
        if rel > 0.72:
            return "stretch"
        return "core"

    def recommend(
        self,
        snapshot: PlayerSnapshot,
        charts: Mapping[str, CanonicalChart] | Sequence[CanonicalChart],
        *,
        profile: PlayerTalentProfile | None = None,
        prefs: UserPrefs | None = None,
        peer_freq_map: Mapping[str, PeerFreqItem] | None = None,
        strategy: Literal["auto", "custom"] = "auto",
        target_rating: int | None = None,
        aggression: AggressionLevel = "balanced",
        ds_min: float | None = None,
        ds_max: float | None = None,
        pool: PoolType = "auto",
        focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all",
        recall_size: int = 15,
        per_tier_limit: int = 5,
        min_cnt: int = 30,
        min_gain: int = 1,
        include_tags: Sequence[str] | None = None,
        exclude_tags: Sequence[str] | None = None,
    ) -> TierRecommendationReport:
        """Execute independent per-0.1-`ds`-tier recall & `personal_diff` reranking."""
        charts_by_uid: Mapping[str, CanonicalChart] = (
            charts if isinstance(charts, Mapping) else {c.chart_uid: c for c in charts}
        )
        if profile is None:
            profile = self.talent_engine.build_profile(snapshot, charts_by_uid)

        # Allow custom_params in UserPrefs to override defaults softly when not explicitly zeroed.
        effective_recall = recall_size
        effective_min_cnt = min_cnt
        if prefs and prefs.custom_params:
            if "recall_size" in prefs.custom_params and recall_size == 15:
                effective_recall = max(1, int(prefs.custom_params["recall_size"]))
            if "min_cnt" in prefs.custom_params and min_cnt == 30:
                effective_min_cnt = max(0, int(prefs.custom_params["min_cnt"]))

        current_rating = snapshot.total_rating or profile.report.total_rating
        b35_scores, b15_scores = split_b50_scores(snapshot, charts_by_uid)
        b35_count = len(b35_scores)
        b15_count = len(b15_scores)
        b35_empty_slots = max(0, B35_SIZE - b35_count)
        b15_empty_slots = max(0, B15_SIZE - b15_count)

        # Never downgrade floor to 0 when a pool has empty slots.
        b35_floor = snapshot.b35_floor or profile.report.b35_floor
        b15_floor = snapshot.b15_floor or profile.report.b15_floor

        # R-05: `pool="auto"` floor-priority selection so B35's larger catalog cannot crowd out B15.
        effective_pool: PoolType
        balanced_fair_split = False
        auto_pool_note: str | None = None
        if pool == "auto":
            if b35_floor > 0 and b15_floor > 0:
                if b15_floor < b35_floor - 2:
                    effective_pool = "b15"
                    auto_pool_note = (
                        f"`pool=\"auto\"` 检测到 B15 地板（{b15_floor}）低于 B35 地板（{b35_floor}）"
                        "超过 2 分，已自动优先推送 **B15** 新歌池。"
                    )
                elif b35_floor < b15_floor - 2:
                    effective_pool = "b35"
                    auto_pool_note = (
                        f"`pool=\"auto\"` 检测到 B35 地板（{b35_floor}）低于 B15 地板（{b15_floor}）"
                        "超过 2 分，已自动优先推送 **B35** 旧歌池。"
                    )
                else:
                    effective_pool = "all"
                    balanced_fair_split = True
                    auto_pool_note = (
                        f"`pool=\"auto\"` 检测到双池地板均衡（B35 {b35_floor} vs B15 {b15_floor}，差值 ≤ 2 分），"
                        "已在各档位内为 B15 预留名额，防止旧歌数量淹没新歌。"
                    )
            elif b15_empty_slots > 0 and b35_empty_slots == 0:
                effective_pool = "b15"
                auto_pool_note = "`pool=\"auto\"` 检测到 B15 仍有空槽且 B35 已满，已优先推送 **B15**。"
            elif b35_empty_slots > 0 and b15_empty_slots == 0:
                effective_pool = "b35"
                auto_pool_note = "`pool=\"auto\"` 检测到 B35 仍有空槽且 B15 已满，已优先推送 **B35**。"
            else:
                effective_pool = "all"
                balanced_fair_split = True
                auto_pool_note = "`pool=\"auto\"` 未检测到单池明显落后，已启用双池均衡名额分配。"
        else:
            effective_pool = pool

        if effective_pool == "b15":
            anchor_floor = b15_floor or b35_floor
        elif effective_pool == "b35":
            anchor_floor = b35_floor or b15_floor
        else:
            anchor_floor = min(b35_floor, b15_floor) if (b35_floor and b15_floor) else (b35_floor or b15_floor)

        goal_rating: int | None = None
        stage_target: int | None = None
        stage_notice: str | None = None

        if strategy == "custom":
            if ds_min is None and ds_max is None:
                raise ValueError("custom strategy requires at least one of ds_min or ds_max.")
            resolved_low = _round_01(ds_min if ds_min is not None else ds_max)  # type: ignore[arg-type]
            resolved_high = _round_01(ds_max if ds_max is not None else ds_min)  # type: ignore[arg-type]
            if resolved_high < resolved_low:
                resolved_low, resolved_high = resolved_high, resolved_low
        else:
            goal_rating, stage_target, stage_notice, resolved_low, resolved_high = (
                self.compute_step_ladder(
                    current_rating=current_rating,
                    floor_rating=anchor_floor,
                    d_top15=profile.report.top15_avg_ds,
                    target_rating=target_rating,
                    aggression=aggression,
                    focus=focus,
                )
            )

        blocked_charts = set(prefs.blocked_charts) if prefs else set()
        blocked_tags = set(prefs.blocked_tags) if prefs else set()
        if exclude_tags:
            blocked_tags.update(t.strip() for t in exclude_tags if t.strip())
        required_tags = {t.strip() for t in (include_tags or []) if t.strip()}

        score_map = {s.chart_uid: s for s in snapshot.scores}
        tier_values = _ds_tiers_desc(resolved_low, resolved_high)

        # Group catalog charts by exact 0.1 `ds` tier (excluding utage & soft-deleted charts).
        charts_by_tier: dict[float, list[CanonicalChart]] = {t: [] for t in tier_values}
        for chart in charts_by_uid.values():
            if is_utage_chart(chart) or chart.is_removed:
                continue
            tier_key = _round_01(chart.ds)
            if tier_key in charts_by_tier:
                charts_by_tier[tier_key].append(chart)

        tiers: list[DsTierGroup] = []
        adaptive_recall_notes: list[str] = []
        total_recs = 0
        d_top15_val = profile.report.top15_avg_ds

        for tier_ds in tier_values:
            use_extended_targets = (
                focus == "stretch"
                or current_rating < 12500
                or (d_top15_val > 0 and tier_ds >= d_top15_val + 0.4)
            )
            tier_targets = EXTENDED_RATING_TARGETS if use_extended_targets else None

            # ----------------------------------------------------------
            # Step A: Eligibility filtering inside THIS 0.1 tier
            # ----------------------------------------------------------
            eligible: list[tuple[CanonicalChart, TierChartRecommendation]] = []
            for chart in charts_by_tier[tier_ds]:
                if chart.cnt < effective_min_cnt:
                    continue
                if effective_pool == "b15" and not chart.is_new:
                    continue
                if effective_pool == "b35" and chart.is_new:
                    continue
                if self._is_blocked_chart(chart, blocked_charts):
                    continue
                chart_tags = set(chart.tags)
                if blocked_tags and (chart_tags & blocked_tags):
                    continue
                if required_tags and not (chart_tags & required_tags):
                    continue

                score = score_map.get(chart.chart_uid)
                current_acc = score.achievement if score is not None else None
                current_chart_rating = score.official_rating if score is not None else None
                pool_floor = b15_floor if chart.is_new else b35_floor

                # Focus-specific eligibility checks.
                if focus == "patch":
                    if current_acc is None or not (99.0 <= current_acc < 100.5):
                        continue

                # Official Rating gains ALWAYS use official `chart.ds`.
                gains = calc_target_gains(
                    chart.ds,
                    current_chart_rating,
                    pool_floor,
                    current_achievement=current_acc,
                    targets=tier_targets,
                    min_gain=min_gain,
                )
                if not gains:
                    continue

                pdiff = self.talent_engine.personal_diff(chart, profile)

                if focus == "anti_weakness":
                    hits_weakness = bool(pdiff.matched_weaknesses) or pdiff.bias_user < -0.02
                    if not hits_weakness:
                        continue
                    # Avoid harsh underrated traps when practicing weaknesses.
                    if chart.fit_diff is not None and chart.fit_diff > chart.ds + 0.35:
                        continue

                peer_item = peer_freq_map.get(chart.chart_uid) if peer_freq_map else None
                is_patch = current_acc is not None and 99.0 <= current_acc < 100.5

                reasons = list(pdiff.reasons)
                if peer_item is not None:
                    reasons.append(f"同分段高频吃分（出现率 {peer_item.freq * 100:.0f}%）")
                if is_patch and current_acc is not None:
                    next_gain = gains[0]
                    if next_gain.acc_delta is not None:
                        reasons.append(
                            f"补分：距 {next_gain.label} 仅差 {next_gain.acc_delta:.2f}%"
                        )

                rec = TierChartRecommendation(
                    chart_uid=chart.chart_uid,
                    title=chart.title,
                    chart_type=chart.chart_type,
                    level_index=chart.level_index,
                    is_new=chart.is_new,
                    pool=chart.pool_name,
                    ds=chart.ds,
                    fit_diff=chart.fit_diff,
                    personal_diff=pdiff.personal_diff,
                    inflate_bonus=pdiff.inflate_bonus,
                    personal_bias=pdiff.bias_user,
                    personal_dividend=pdiff.personal_dividend,
                    current_achievement=current_acc,
                    current_rating=current_chart_rating,
                    is_patch=is_patch,
                    cnt=chart.cnt,
                    sss_rate=chart.sss_rate,
                    sssp_rate=chart.sssp_rate,
                    peer_freq=peer_item.freq if peer_item is not None else None,
                    peer_median_acc=peer_item.median_acc if peer_item is not None else None,
                    matched_strengths=pdiff.matched_strengths,
                    matched_weaknesses=pdiff.matched_weaknesses,
                    tags=list(chart.tags),
                    target_gains=gains,
                    reasons=reasons,
                )
                eligible.append((chart, rec))

            if not eligible:
                continue

            # ----------------------------------------------------------
            # Step B: Adaptive L1 Recall using 14-bucket `dist` on high/stretch tiers (R-06)
            # ----------------------------------------------------------
            sssp_vals = [c.sssp_rate for c, _ in eligible if c.sssp_rate is not None]
            med_sssp = float(median(sssp_vals)) if sssp_vals else 0.0
            is_high_or_stretch = (
                med_sssp < 0.05
                or focus == "stretch"
                or (d_top15_val > 0 and tier_ds > d_top15_val + 0.3)
            )
            recall_mode = "sssp"
            if is_high_or_stretch:
                sss_vals = [c.sss_rate for c, _ in eligible if c.sss_rate is not None]
                med_sss = float(median(sss_vals)) if sss_vals else 0.0
                if med_sss >= 0.05:
                    recall_mode = "sss"
                else:
                    ss_vals = [
                        r
                        for c, _ in eligible
                        if (r := c.rank_or_above_rate(_SS_BUCKET_IDX)) is not None
                    ]
                    if ss_vals and float(median(ss_vals)) >= 0.05:
                        recall_mode = "ss"
                    else:
                        s_plus_vals = [
                            r
                            for c, _ in eligible
                            if (r := c.rank_or_above_rate(_S_PLUS_BUCKET_IDX)) is not None
                        ]
                        recall_mode = "s_plus" if s_plus_vals else "sss"

            def _rate_or_neg(val: float | None) -> float:
                return val if val is not None else -1.0

            if recall_mode == "sss":
                sort_key_recall = lambda pair: (
                    _rate_or_neg(pair[0].sss_rate),
                    _rate_or_neg(pair[0].rank_or_above_rate(_SS_BUCKET_IDX)),
                    _rate_or_neg(pair[0].sssp_rate),
                    pair[0].cnt,
                )
            elif recall_mode == "ss":
                sort_key_recall = lambda pair: (
                    _rate_or_neg(pair[0].rank_or_above_rate(_SS_BUCKET_IDX)),
                    _rate_or_neg(pair[0].rank_or_above_rate(_S_PLUS_BUCKET_IDX)),
                    _rate_or_neg(pair[0].sss_rate),
                    pair[0].cnt,
                )
            elif recall_mode == "s_plus":
                sort_key_recall = lambda pair: (
                    _rate_or_neg(pair[0].rank_or_above_rate(_S_PLUS_BUCKET_IDX)),
                    _rate_or_neg(pair[0].rank_or_above_rate(_SS_BUCKET_IDX)),
                    _rate_or_neg(pair[0].sss_rate),
                    pair[0].cnt,
                )
            else:
                sort_key_recall = lambda pair: (
                    _rate_or_neg(pair[0].sssp_rate),
                    _rate_or_neg(pair[0].sss_rate),
                    pair[0].cnt,
                )

            if recall_mode != "sssp":
                mode_label = {"sss": "SSS", "ss": "SS", "s_plus": "S+"}[recall_mode]
                adaptive_recall_notes.append(f"{tier_ds:.1f} 档（{mode_label}率）")

            eligible.sort(key=sort_key_recall, reverse=True)
            if balanced_fair_split:
                b15_eligible = [p for p in eligible if p[0].is_new]
                b35_eligible = [p for p in eligible if not p[0].is_new]
                if b15_eligible and b35_eligible:
                    b15_quota = min(len(b15_eligible), max(2, effective_recall // 3))
                    b35_quota = min(len(b35_eligible), max(0, effective_recall - b15_quota))
                    recalled = list(b15_eligible[:b15_quota]) + list(b35_eligible[:b35_quota])
                    if len(recalled) < effective_recall:
                        used = {c.chart_uid for c, _ in recalled}
                        rest = [p for p in eligible if p[0].chart_uid not in used]
                        recalled.extend(rest[: effective_recall - len(recalled)])
                else:
                    recalled = list(eligible[:effective_recall])
            else:
                recalled = list(eligible[:effective_recall])

            recalled_uids = {c.chart_uid for c, _ in recalled}
            # Promote peer high-frequency hits into the recall pool if not already recalled.
            if peer_freq_map:
                peer_extras = [
                    pair
                    for pair in eligible
                    if pair[1].peer_freq is not None and pair[0].chart_uid not in recalled_uids
                ]
                peer_extras.sort(key=lambda pair: pair[1].peer_freq or 0.0, reverse=True)
                recalled.extend(peer_extras)

            # ----------------------------------------------------------
            # Step C: Personal Re-rank inside the recall pool
            # ----------------------------------------------------------
            if focus == "anti_weakness":
                # Keep weakness-training charts ordered by friendliest global `fit_diff`.
                rerank_key = lambda pair: (
                    pair[1].fit_diff if pair[1].fit_diff is not None else pair[1].ds,
                    -(pair[1].sssp_rate or -1.0),
                    -(pair[1].sss_rate or -1.0),
                    -pair[1].cnt,
                )
            else:
                # Default: sort ascending by `personal_diff` (strengths float up, weaknesses sink).
                rerank_key = lambda pair: (
                    pair[1].personal_diff,
                    -(pair[1].sssp_rate or -1.0),
                    -(pair[1].sss_rate or -1.0),
                    -pair[1].cnt,
                )
            recalled.sort(key=rerank_key)

            if balanced_fair_split and per_tier_limit >= 2:
                b15_rec = [p for p in recalled if p[0].is_new]
                b35_rec = [p for p in recalled if not p[0].is_new]
                if b15_rec and b35_rec:
                    b15_keep = min(len(b15_rec), max(1, round(per_tier_limit * 0.4)))
                    b35_keep = min(len(b35_rec), max(1, per_tier_limit - b15_keep))
                    chosen_pairs = b15_rec[:b15_keep] + b35_rec[:b35_keep]
                    if len(chosen_pairs) < per_tier_limit:
                        used_uids = {c.chart_uid for c, _ in chosen_pairs}
                        extras = [p for p in recalled if p[0].chart_uid not in used_uids]
                        chosen_pairs.extend(extras[: per_tier_limit - len(chosen_pairs)])
                    chosen_pairs.sort(key=rerank_key)
                    selected = [rec for _chart, rec in chosen_pairs]
                else:
                    selected = [rec for _chart, rec in recalled[:per_tier_limit]]
            else:
                selected = [rec for _chart, rec in recalled[:per_tier_limit]]
            role = self._assign_tier_role(
                tier_ds, resolved_low, resolved_high, profile.report.top15_avg_ds
            )
            tiers.append(
                DsTierGroup(
                    ds=tier_ds,
                    role=role,
                    role_label=_ROLE_LABELS[role],
                    candidate_pool_size=len(recalled),
                    recommendations=selected,
                )
            )
            total_recs += len(selected)

        slot_fill_notice = format_slot_fill_notice(
            b35_count=b35_count,
            b15_count=b15_count,
            b35_floor=b35_floor,
            b15_floor=b15_floor,
            current_rating=current_rating,
            target_rating=goal_rating,
        )

        notes: list[str] = []
        if auto_pool_note:
            notes.append(auto_pool_note)
        if adaptive_recall_notes:
            notes.append(
                f"高难/越级自适应召回：{'、'.join(adaptive_recall_notes)}已自动切换为更稳健的档位达成率召回，避免极低 SSS+ 率噪音主导。"
            )
        if focus == "patch":
            notes.append("临门一脚补分榜：仅保留 99.0%–100.4999% 且再推能产生真实净涨分的谱面。")
        elif focus == "anti_weakness":
            notes.append("补短板专项榜：筛选命中弱项但全网拟合友好的练习曲，按 `fit_diff` 升序排列。")
        elif focus == "stretch":
            notes.append("越级练底力榜：目标区间已自动上移 0.3 定数。")

        return TierRecommendationReport(
            account_key=snapshot.account_key,
            strategy=strategy,
            focus=focus,
            aggression=aggression,
            current_rating=current_rating,
            goal_rating=goal_rating,
            stage_target_rating=stage_target,
            stage_notice=stage_notice,
            b35_floor=b35_floor,
            b15_floor=b15_floor,
            b35_count=b35_count,
            b15_count=b15_count,
            b35_empty_slots=b35_empty_slots,
            b15_empty_slots=b15_empty_slots,
            ds_min=resolved_low,
            ds_max=resolved_high,
            pool=pool,
            effective_pool=effective_pool,
            slot_fill_notice=slot_fill_notice,
            tiers=tiers,
            total_recommendations=total_recs,
            notes=notes,
        )

    @staticmethod
    def _is_blocked_chart(chart: CanonicalChart, blocked_charts: set[str]) -> bool:
        if not blocked_charts:
            return False
        if chart.chart_uid in blocked_charts:
            return True
        if chart.title in blocked_charts:
            return True
        for src_id in chart.source_ids.values():
            if src_id in blocked_charts:
                return True
        return False


def format_tier_report_markdown(report: TierRecommendationReport) -> str:
    """Format a `TierRecommendationReport` into clean markdown matching plan v1.4."""
    lines: list[str] = []
    eff_pool = report.effective_pool or report.pool
    pool_str = (
        f"auto→{eff_pool.upper()}"
        if report.pool == "auto" and report.effective_pool
        else eff_pool.upper()
    )
    header = (
        f"**当前 Rating：{report.current_rating} ｜ "
        f"B35 地板：{report.b35_floor} / B15 地板：{report.b15_floor} ｜ "
        f"推送池：`{pool_str}` ｜ "
        f"推荐区间：`{report.ds_min:.1f} ~ {report.ds_max:.1f}`**"
    )
    lines.append(header)
    if report.slot_fill_notice:
        lines.append(f"> {report.slot_fill_notice}")
    if report.stage_notice:
        lines.append(f"> {report.stage_notice}")
    for note in report.notes:
        lines.append(f"> {note}")

    if not report.tiers:
        lines.append("\n当前筛选条件下没有找到可净涨分的推荐谱面。")
        return "\n".join(lines)

    role_emoji = {"safe": "🟢", "core": "🔵", "stretch": "🟠"}
    for tier in report.tiers:
        emoji = role_emoji.get(tier.role, "⚪")
        lines.append(f"\n**【{tier.ds:.1f} 档】**{emoji} {tier.role_label}（召回池 {tier.candidate_pool_size} 首）")
        for idx, rec in enumerate(tier.recommendations, start=1):
            diff_label = DIFFICULTY_NAMES.get(rec.level_index, str(rec.level_index))
            short_diff = {"BASIC": "BAS", "ADVANCED": "ADV", "EXPERT": "EXP", "MASTER": "MAS", "Re:MASTER": "Re:M"}.get(
                diff_label, diff_label
            )
            pool_tag = "B15" if rec.is_new else "B35"
            if rec.current_achievement is not None:
                status = f"当前 `{rec.current_achievement:.2f}%`" + ("（补分）" if rec.is_patch else "")
            else:
                status = "未游玩"
            fit_str = f"{rec.fit_diff:.2f}" if rec.fit_diff is not None else "-"
            sssp_str = f" ｜ 全网 SSS+率 {rec.sssp_rate * 100:.0f}%" if rec.sssp_rate is not None else ""
            peer_str = f" ｜ 标杆 {rec.peer_freq * 100:.0f}%" if rec.peer_freq is not None else ""
            strength_str = f" ｜ 强项：`{'/'.join(rec.matched_strengths)}`" if rec.matched_strengths else ""
            weak_str = f" ｜ 短板：`{'/'.join(rec.matched_weaknesses)}`" if rec.matched_weaknesses else ""

            lines.append(
                f"{idx}. **{rec.title} [{short_diff} {rec.chart_type.upper()} / {pool_tag}]** `{rec.chart_uid}` — "
                f"{status} ｜ `ds {rec.ds:.1f} / 拟合 {fit_str} / 体感 {rec.personal_diff:.2f}`"
                f"{sssp_str}{peer_str}{strength_str}{weak_str}"
            )
            if rec.target_gains:
                gain_parts = [f"**{g.label} `+{g.gain}`**" for g in rec.target_gains]
                extra = ""
                if rec.is_patch and rec.target_gains[0].acc_delta is not None:
                    extra = f"（距 {rec.target_gains[0].label} 仅差 `{rec.target_gains[0].acc_delta:.2f}%`）"
                lines.append(f"   - 达成收益：{' ｜ '.join(gain_parts)}{extra}")

    return "\n".join(lines)


__all__ = [
    "TierRecommenderEngine",
    "format_tier_report_markdown",
]
