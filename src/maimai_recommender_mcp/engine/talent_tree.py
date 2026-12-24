"""Player 6-dimension talent tree, Layer 2 tag biases, and `personal_diff` engine.

STRICT DESIGN RULE:
- Official `ds` is used ONLY for real Rating calculation via `data.rating`.
- `personal_diff` is used ONLY for ranking, difficulty evaluation, and explanations.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median

from maimai_recommender_mcp.data.rating import calc_target_gains, get_rank_label
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartFitReport,
    PlayerSnapshot,
    TalentDimension,
    TalentTreeReport,
)

MIN_PERSONAL_BIAS = -0.8
MAX_PERSONAL_BIAS = 0.8
DEFAULT_STD_DEV_FLOOR = 0.3
DEFAULT_FALLBACK_STD_DEV = 0.5
OVERPERFORM_CLAMP = 4.0

# 6 universal Layer 1 dimension definitions (key, display label, short label, description).
LAYER1_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("tap", "点击底力 (Tap)", "点击", "高 Tap 占比谱面的相对超常表现"),
    ("slide", "星星滑键 (Slide)", "星星", "高 Slide 占比谱面的相对超常表现"),
    ("hold_touch", "长条触控 (Hold/Touch)", "长条触控", "复合 Hold 与 DX Touch 占比谱面的表现"),
    ("break", "绝赞抗压 (Break)", "绝赞", "高 Break 权重谱面下的稳态抗压能力"),
    ("notes", "耐力物量 (Notes)", "耐力物量", "高总物量谱面上的持久力表现"),
    ("bpm", "高速爆发 / 控准 (BPM)", "BPM", "高 BPM (≥180) 爆发与中低 BPM (<145) 控准表现"),
)

_DIMENSION_SHORT_LABELS: dict[str, str] = {key: short for key, _label, short, _desc in LAYER1_SPECS}

HIGH_BPM_THRESHOLD = 180.0
LOW_BPM_THRESHOLD = 145.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _ramp(value: float, low: float, high: float) -> float:
    """Linear ramp from 0.0 at `low` to 1.0 at `high`, clamped to [0, 1]."""
    if high <= low:
        return 1.0 if value >= high else 0.0
    return _clamp((value - low) / (high - low), 0.0, 1.0)


def is_utage_chart(chart: CanonicalChart) -> bool:
    """Best-effort detection of utage/festival charts excluded from Rating."""
    if chart.ds <= 0:
        return True
    if chart.genre and "宴" in chart.genre:
        return True
    if chart.level_label and "宴" in chart.level_label:
        return True
    uid_lower = chart.chart_uid.lower()
    if "utage" in uid_lower:
        return True
    df_id = chart.source_ids.get("diving_fish")
    if df_id and df_id.isdigit() and int(df_id) >= 100000:
        return True
    return False


def _chart_dimension_affinities(chart: CanonicalChart) -> dict[str, float]:
    """Compute continuous [0, 1] affinity of a chart toward each universal hard attribute."""
    notes = chart.notes
    total = notes.total_notes
    if total <= 0:
        affinities = {
            "tap": 0.0,
            "slide": 0.0,
            "hold_touch": 0.0,
            "break": 0.0,
            "notes": 0.0,
        }
    else:
        affinities = {
            "tap": _ramp(notes.tap_ratio, 0.50, 0.72),
            "slide": _ramp(notes.slide_ratio, 0.08, 0.22),
            "hold_touch": _ramp(notes.hold_touch_ratio, 0.12, 0.30),
            "break": _ramp(notes.break_ratio, 0.025, 0.075),
            "notes": _ramp(float(total), 550.0, 1050.0),
        }
    return affinities


def _chart_bpm_sub_affinities(chart: CanonicalChart) -> tuple[float, float]:
    """Return `(high_bpm_affinity, low_bpm_affinity)` for a chart."""
    if chart.bpm is None or chart.bpm <= 0:
        return 0.0, 0.0
    if chart.bpm >= HIGH_BPM_THRESHOLD:
        return _ramp(chart.bpm, HIGH_BPM_THRESHOLD - 5.0, 220.0), 0.0
    if chart.bpm < LOW_BPM_THRESHOLD:
        return 0.0, _ramp(LOW_BPM_THRESHOLD - chart.bpm, 0.0, 40.0)
    return 0.0, 0.0


def _weighted_shrunk_mean(
    pairs: Sequence[tuple[float, float]],
    *,
    prior_strength: float,
) -> tuple[float, float, float, int]:
    """Return `(shrunk_mean, confidence, effective_weight, sample_count)`."""
    if not pairs:
        return 0.0, 0.0, 0.0, 0
    total_w = 0.0
    weighted_sum = 0.0
    count = 0
    for weight, value in pairs:
        if weight <= 0.0:
            continue
        total_w += weight
        weighted_sum += weight * value
        count += 1
    if total_w <= 0.0:
        return 0.0, 0.0, 0.0, 0
    shrunk = weighted_sum / (total_w + prior_strength)
    confidence = total_w / (total_w + prior_strength)
    return shrunk, confidence, total_w, count


def _op_to_score(overperform_shrunk: float) -> float:
    return round(_clamp(50.0 + overperform_shrunk * 25.0, 0.0, 100.0), 1)


def _op_to_bias(overperform_shrunk: float, *, max_abs: float = 0.5) -> float:
    return round(_clamp(overperform_shrunk * 0.35, -max_abs, max_abs), 3)


@dataclass
class PersonalDiffResult:
    """Detailed explanation of `personal_diff` for one chart against a player profile."""

    ds: float
    fit_diff: float | None
    base_diff: float
    personal_diff: float
    bias_user: float
    inflate_bonus: float
    personal_dividend: float
    layer1_bias: float
    layer2_bias: float
    dimension_impacts: dict[str, float] = field(default_factory=dict)
    tag_impacts: dict[str, float] = field(default_factory=dict)
    matched_strengths: list[str] = field(default_factory=list)
    matched_weaknesses: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class PlayerTalentProfile:
    """Computed internal talent profile driving `personal_diff` and step-ladder anchors."""

    account_key: str
    report: TalentTreeReport
    dimension_biases: dict[str, float] = field(default_factory=dict)
    bpm_high_bias: float = 0.0
    bpm_low_bias: float = 0.0
    bpm_high_samples: int = 0
    bpm_low_samples: int = 0
    tag_biases: dict[str, float] = field(default_factory=dict)
    tag_samples: dict[str, int] = field(default_factory=dict)
    b35_mean_ds: float = 0.0
    b15_mean_ds: float = 0.0
    b35_mean_fit_diff: float | None = None
    b15_mean_fit_diff: float | None = None


class TalentTreeEngine:
    """Computes B50 diagnostics, 6-axis talent radar, tag biases, and `personal_diff`."""

    def __init__(
        self,
        *,
        dim_prior_strength: float = 4.0,
        tag_prior_strength: float = 3.5,
        min_affinity_weight: float = 0.2,
        std_dev_floor: float = DEFAULT_STD_DEV_FLOOR,
        max_axis_bias: float = 0.5,
        max_tag_bias: float = 0.4,
    ) -> None:
        self.dim_prior_strength = dim_prior_strength
        self.tag_prior_strength = tag_prior_strength
        self.min_affinity_weight = min_affinity_weight
        self.std_dev_floor = std_dev_floor
        self.max_axis_bias = max_axis_bias
        self.max_tag_bias = max_tag_bias

    def compute_overperform(self, score: CanonicalScore, chart: CanonicalChart) -> float | None:
        """Compute clamped overperform score `(my_acc - global_avg) / max(std_dev, 0.3)`."""
        if chart.global_avg is None:
            return None
        std = chart.std_dev if (chart.std_dev is not None and chart.std_dev > 0) else DEFAULT_FALLBACK_STD_DEV
        denom = max(std, self.std_dev_floor)
        raw = (score.achievement - chart.global_avg) / denom
        return _clamp(raw, -OVERPERFORM_CLAMP, OVERPERFORM_CLAMP)

    def _split_b50(
        self,
        snapshot: PlayerSnapshot,
        charts_by_uid: Mapping[str, CanonicalChart],
    ) -> tuple[list[CanonicalScore], list[CanonicalScore]]:
        b35_set = set(snapshot.b35_uids)
        b15_set = set(snapshot.b15_uids)
        b35_scores: list[CanonicalScore] = []
        b15_scores: list[CanonicalScore] = []
        for s in snapshot.scores:
            chart = charts_by_uid.get(s.chart_uid)
            if s.chart_uid in b15_set:
                b15_scores.append(s)
            elif s.chart_uid in b35_set:
                b35_scores.append(s)
            elif s.in_b50:
                if s.is_b15 or (chart is not None and chart.is_new):
                    b15_scores.append(s)
                else:
                    b35_scores.append(s)
        if not b35_scores and not b15_scores and snapshot.scores:
            for s in snapshot.scores:
                chart = charts_by_uid.get(s.chart_uid)
                if s.is_b15 or (chart is not None and chart.is_new):
                    b15_scores.append(s)
                else:
                    b35_scores.append(s)
            b35_scores = sorted(b35_scores, key=lambda x: x.official_rating, reverse=True)[:35]
            b15_scores = sorted(b15_scores, key=lambda x: x.official_rating, reverse=True)[:15]
        return b35_scores, b15_scores

    def build_profile(
        self,
        snapshot: PlayerSnapshot,
        charts: Mapping[str, CanonicalChart] | Sequence[CanonicalChart],
    ) -> PlayerTalentProfile:
        """Build full `PlayerTalentProfile` (including `TalentTreeReport`) from snapshot + catalog."""
        charts_by_uid: Mapping[str, CanonicalChart] = (
            charts if isinstance(charts, Mapping) else {c.chart_uid: c for c in charts}
        )

        # --------------------------------------------------------------
        # 1. B50 Structure Diagnostics
        # --------------------------------------------------------------
        b35_scores, b15_scores = self._split_b50(snapshot, charts_by_uid)
        b35_ratings = sorted((s.official_rating for s in b35_scores), reverse=True)
        b15_ratings = sorted((s.official_rating for s in b15_scores), reverse=True)

        b35_rating = snapshot.b35_rating or sum(b35_ratings)
        b15_rating = snapshot.b15_rating or sum(b15_ratings)
        total_rating = snapshot.total_rating or (b35_rating + b15_rating)

        b35_floor = snapshot.b35_floor or (b35_ratings[-1] if b35_ratings else 0)
        b15_floor = snapshot.b15_floor or (b15_ratings[-1] if b15_ratings else 0)
        b35_median = float(median(b35_ratings)) if b35_ratings else 0.0
        b15_median = float(median(b15_ratings)) if b15_ratings else 0.0

        b35_ds_vals = [
            charts_by_uid[s.chart_uid].ds
            for s in b35_scores
            if s.chart_uid in charts_by_uid and not is_utage_chart(charts_by_uid[s.chart_uid])
        ]
        b15_ds_vals = [
            charts_by_uid[s.chart_uid].ds
            for s in b15_scores
            if s.chart_uid in charts_by_uid and not is_utage_chart(charts_by_uid[s.chart_uid])
        ]
        b35_fit_vals = [
            charts_by_uid[s.chart_uid].fit_diff
            for s in b35_scores
            if s.chart_uid in charts_by_uid and charts_by_uid[s.chart_uid].fit_diff is not None
        ]
        b15_fit_vals = [
            charts_by_uid[s.chart_uid].fit_diff
            for s in b15_scores
            if s.chart_uid in charts_by_uid and charts_by_uid[s.chart_uid].fit_diff is not None
        ]

        b35_mean_ds = round(sum(b35_ds_vals) / len(b35_ds_vals), 2) if b35_ds_vals else 0.0
        b15_mean_ds = round(sum(b15_ds_vals) / len(b15_ds_vals), 2) if b15_ds_vals else 0.0
        b35_mean_fit = (
            round(sum(b35_fit_vals) / len(b35_fit_vals), 2) if b35_fit_vals else None
        )
        b15_mean_fit = (
            round(sum(b15_fit_vals) / len(b15_fit_vals), 2) if b15_fit_vals else None
        )

        all_b50_scores = sorted(
            b35_scores + b15_scores,
            key=lambda s: s.official_rating,
            reverse=True,
        )
        top15_ds_vals = [
            charts_by_uid[s.chart_uid].ds
            for s in all_b50_scores[:15]
            if s.chart_uid in charts_by_uid and not is_utage_chart(charts_by_uid[s.chart_uid])
        ]
        if top15_ds_vals:
            top15_avg_ds = round(sum(top15_ds_vals) / len(top15_ds_vals), 2)
        else:
            all_ds = b35_ds_vals + b15_ds_vals
            top15_avg_ds = (
                round(sum(all_ds) / len(all_ds), 2)
                if all_ds
                else (round((total_rating / 50.0) / 22.0 + 1.4, 2) if total_rating > 0 else 0.0)
            )

        all_fit_vals = b35_fit_vals + b15_fit_vals
        avg_fit_diff = round(sum(all_fit_vals) / len(all_fit_vals), 2) if all_fit_vals else None

        notes: list[str] = []
        if b35_scores and b15_scores:
            b35_avg_r = b35_rating / max(len(b35_scores), 1)
            b15_avg_r = b15_rating / max(len(b15_scores), 1)
            gap = b35_avg_r - b15_avg_r
            notes.append(
                f"B35 均值 {b35_avg_r:.1f}（地板 {b35_floor} / 中位 {b35_median:.0f} / 均定数 {b35_mean_ds:.2f}"
                + (f" / 均拟合 {b35_mean_fit:.2f}" if b35_mean_fit is not None else "")
                + "）"
            )
            notes.append(
                f"B15 均值 {b15_avg_r:.1f}（地板 {b15_floor} / 中位 {b15_median:.0f} / 均定数 {b15_mean_ds:.2f}"
                + (f" / 均拟合 {b15_mean_fit:.2f}" if b15_mean_fit is not None else "")
                + "）"
            )
            if gap >= 5.0:
                notes.append(f"B15 明显落后 B35（单曲均分低 {gap:.1f} 分），优先补 B15 新歌性价比最高。")
            elif gap <= -5.0:
                notes.append(f"B35 明显落后 B15（单曲均分低 {-gap:.1f} 分），建议回补老歌稳定抬地板。")
            else:
                notes.append(f"B35 与 B15 结构均衡（单曲均分差 {abs(gap):.1f} 分），双池均可同步推分。")

        # --------------------------------------------------------------
        # 2. Layer 1 (6-axis universal hard attrs) & Layer 2 (tags)
        # --------------------------------------------------------------
        dim_pairs: dict[str, list[tuple[float, float]]] = {
            "tap": [],
            "slide": [],
            "hold_touch": [],
            "break": [],
            "notes": [],
        }
        bpm_high_pairs: list[tuple[float, float]] = []
        bpm_low_pairs: list[tuple[float, float]] = []
        tag_pairs: dict[str, list[tuple[float, float]]] = {}

        sample_scores_count = 0
        for score in snapshot.scores:
            chart = charts_by_uid.get(score.chart_uid)
            if chart is None or is_utage_chart(chart):
                continue
            op = self.compute_overperform(score, chart)
            if op is None:
                continue
            sample_scores_count += 1
            sample_reliability = _clamp(chart.cnt / 50.0, 0.25, 1.0) if chart.cnt > 0 else 1.0

            affinities = _chart_dimension_affinities(chart)
            for key, aff in affinities.items():
                if aff >= self.min_affinity_weight:
                    dim_pairs[key].append((aff * sample_reliability, op))

            hi_aff, lo_aff = _chart_bpm_sub_affinities(chart)
            if hi_aff > 0:
                bpm_high_pairs.append((max(hi_aff, 0.4) * sample_reliability, op))
            elif lo_aff > 0:
                bpm_low_pairs.append((max(lo_aff, 0.4) * sample_reliability, op))

            for tag in chart.tags:
                clean_tag = tag.strip()
                if not clean_tag:
                    continue
                tag_pairs.setdefault(clean_tag, []).append((sample_reliability, op))

        dimensions: list[TalentDimension] = []
        dimension_biases: dict[str, float] = {}

        for key, label, _short, desc in LAYER1_SPECS:
            if key == "bpm":
                hi_mean, hi_conf, _hi_w, hi_cnt = _weighted_shrunk_mean(
                    bpm_high_pairs, prior_strength=self.dim_prior_strength
                )
                lo_mean, lo_conf, _lo_w, lo_cnt = _weighted_shrunk_mean(
                    bpm_low_pairs, prior_strength=self.dim_prior_strength
                )
                bpm_high_bias = _op_to_bias(hi_mean, max_abs=self.max_axis_bias)
                bpm_low_bias = _op_to_bias(lo_mean, max_abs=self.max_axis_bias)

                if hi_cnt > 0:
                    chosen_mean = hi_mean
                    chosen_conf = hi_conf
                    chosen_bias = bpm_high_bias
                elif lo_cnt > 0:
                    chosen_mean = lo_mean
                    chosen_conf = lo_conf
                    chosen_bias = bpm_low_bias
                else:
                    chosen_mean = 0.0
                    chosen_conf = 0.0
                    chosen_bias = 0.0

                detail = (
                    f"{desc}（高BPM≥180 偏移 {bpm_high_bias:+.2f} [{hi_cnt}首] / "
                    f"中低BPM<145 偏移 {bpm_low_bias:+.2f} [{lo_cnt}首]）"
                )
                dimensions.append(
                    TalentDimension(
                        key=key,
                        label=label,
                        score=_op_to_score(chosen_mean),
                        overperform_mean=round(chosen_mean, 3),
                        bias=chosen_bias,
                        sample_count=hi_cnt + lo_cnt,
                        confidence=round(chosen_conf, 3),
                        description=detail,
                    )
                )
                dimension_biases[key] = chosen_bias
                continue

            mean_op, conf, _w, cnt = _weighted_shrunk_mean(
                dim_pairs[key], prior_strength=self.dim_prior_strength
            )
            bias = _op_to_bias(mean_op, max_abs=self.max_axis_bias)
            dimension_biases[key] = bias
            dimensions.append(
                TalentDimension(
                    key=key,
                    label=label,
                    score=_op_to_score(mean_op),
                    overperform_mean=round(mean_op, 3),
                    bias=bias,
                    sample_count=cnt,
                    confidence=round(conf, 3),
                    description=desc,
                )
            )

        tag_biases: dict[str, float] = {}
        tag_samples: dict[str, int] = {}
        for tag, pairs in sorted(tag_pairs.items()):
            mean_op, _conf, _w, cnt = _weighted_shrunk_mean(
                pairs, prior_strength=self.tag_prior_strength
            )
            if cnt <= 0:
                continue
            tag_biases[tag] = _op_to_bias(mean_op, max_abs=self.max_tag_bias)
            tag_samples[tag] = cnt

        strengths: list[str] = []
        weaknesses: list[str] = []
        for dim in dimensions:
            if dim.key == "bpm":
                if bpm_high_samples_ok(len(bpm_high_pairs)) and bpm_high_bias >= 0.08:
                    strengths.append("高BPM爆发")
                elif bpm_high_samples_ok(len(bpm_high_pairs)) and bpm_high_bias <= -0.08:
                    weaknesses.append("高BPM爆发")
                if bpm_high_samples_ok(len(bpm_low_pairs)) and bpm_low_bias >= 0.08:
                    strengths.append("中低BPM控准")
                elif bpm_high_samples_ok(len(bpm_low_pairs)) and bpm_low_bias <= -0.08:
                    weaknesses.append("中低BPM控准")
                continue
            short = _DIMENSION_SHORT_LABELS[dim.key]
            if dim.sample_count >= 2 and dim.score >= 58.0:
                strengths.append(short)
            elif dim.sample_count >= 2 and dim.score <= 42.0:
                weaknesses.append(short)

        for tag, bias in sorted(tag_biases.items(), key=lambda kv: abs(kv[1]), reverse=True):
            if tag_samples.get(tag, 0) < 2:
                continue
            if bias >= 0.08:
                strengths.append(tag)
            elif bias <= -0.08:
                weaknesses.append(tag)

        if sample_scores_count == 0:
            notes.append("当前没有足够的全网统计样本来计算超常表现，6 维天赋树已回退到中性基准 50.0。")

        report = TalentTreeReport(
            account_key=snapshot.account_key,
            total_rating=total_rating,
            b35_rating=b35_rating,
            b15_rating=b15_rating,
            b35_floor=b35_floor,
            b15_floor=b15_floor,
            b35_median=round(b35_median, 1),
            b15_median=round(b15_median, 1),
            top15_avg_ds=top15_avg_ds,
            avg_fit_diff=avg_fit_diff,
            sample_scores_count=sample_scores_count,
            dimensions=dimensions,
            tag_biases=tag_biases,
            tag_samples=tag_samples,
            strengths=strengths,
            weaknesses=weaknesses,
            notes=notes,
        )

        return PlayerTalentProfile(
            account_key=snapshot.account_key,
            report=report,
            dimension_biases=dimension_biases,
            bpm_high_bias=bpm_high_bias,
            bpm_low_bias=bpm_low_bias,
            bpm_high_samples=len(bpm_high_pairs),
            bpm_low_samples=len(bpm_low_pairs),
            tag_biases=tag_biases,
            tag_samples=tag_samples,
            b35_mean_ds=b35_mean_ds,
            b15_mean_ds=b15_mean_ds,
            b35_mean_fit_diff=b35_mean_fit,
            b15_mean_fit_diff=b15_mean_fit,
        )

    def personal_diff(
        self,
        chart: CanonicalChart,
        profile: PlayerTalentProfile,
    ) -> PersonalDiffResult:
        """Estimate personal effective difficulty for ranking ONLY (never official rating).

        `personal_diff = fit_diff - bias_user`, where `bias_user` is clamped to `[-0.8, +0.8]`.
        Strength -> positive bias -> lower `personal_diff` (easier).
        Weakness -> negative bias -> higher `personal_diff` (harder).
        """
        base_diff = chart.fit_diff if chart.fit_diff is not None else chart.ds
        inflate_bonus = round(chart.ds - base_diff, 3)

        dimension_impacts: dict[str, float] = {}
        matched_strengths: list[str] = []
        matched_weaknesses: list[str] = []

        affinities = _chart_dimension_affinities(chart)
        weight_sum = 0.0
        weighted_bias_sum = 0.0
        for key, aff in affinities.items():
            if aff < self.min_affinity_weight:
                continue
            axis_bias = profile.dimension_biases.get(key, 0.0)
            impact = aff * axis_bias
            if abs(impact) >= 0.005:
                dimension_impacts[key] = round(impact, 3)
            weight_sum += aff
            weighted_bias_sum += impact
            short = _DIMENSION_SHORT_LABELS[key]
            if impact >= 0.05:
                matched_strengths.append(short)
            elif impact <= -0.05:
                matched_weaknesses.append(short)

        hi_aff, lo_aff = _chart_bpm_sub_affinities(chart)
        if hi_aff > 0:
            bpm_impact = max(hi_aff, 0.5) * profile.bpm_high_bias
            if abs(bpm_impact) >= 0.005:
                dimension_impacts["bpm_high"] = round(bpm_impact, 3)
            weight_sum += max(hi_aff, 0.5)
            weighted_bias_sum += bpm_impact
            if bpm_impact >= 0.05:
                matched_strengths.append("高BPM")
            elif bpm_impact <= -0.05:
                matched_weaknesses.append("高BPM")
        elif lo_aff > 0:
            bpm_impact = max(lo_aff, 0.5) * profile.bpm_low_bias
            if abs(bpm_impact) >= 0.005:
                dimension_impacts["bpm_low"] = round(bpm_impact, 3)
            weight_sum += max(lo_aff, 0.5)
            weighted_bias_sum += bpm_impact
            if bpm_impact >= 0.05:
                matched_strengths.append("中低BPM")
            elif bpm_impact <= -0.05:
                matched_weaknesses.append("中低BPM")

        denom = max(1.0, weight_sum * 0.5)
        layer1_bias = weighted_bias_sum / denom if denom > 0 else 0.0

        # Layer 2: DXRating community tags (smoothly degrades to 0 when chart has no tags).
        tag_impacts: dict[str, float] = {}
        matched_tag_biases: list[float] = []
        for tag in chart.tags:
            if tag in profile.tag_biases:
                tb = profile.tag_biases[tag]
                if abs(tb) >= 0.005:
                    tag_impacts[tag] = round(tb, 3)
                matched_tag_biases.append(tb)
                if tb >= 0.06:
                    matched_strengths.append(tag)
                elif tb <= -0.06:
                    matched_weaknesses.append(tag)

        layer2_bias = (
            sum(matched_tag_biases) / len(matched_tag_biases)
            if matched_tag_biases
            else 0.0
        )

        bias_user = round(
            _clamp(layer1_bias + layer2_bias, MIN_PERSONAL_BIAS, MAX_PERSONAL_BIAS),
            3,
        )
        p_diff = round(base_diff - bias_user, 3)
        dividend = round(chart.ds - p_diff, 3)

        reasons: list[str] = []
        if inflate_bonus >= 0.1:
            reasons.append(f"大众水谱红利 +{inflate_bonus:.2f}（拟合 {base_diff:.2f} < 官方 {chart.ds:.1f}）")
        elif inflate_bonus <= -0.1:
            reasons.append(f"拟合偏难 {inflate_bonus:+.2f}（拟合 {base_diff:.2f} > 官方 {chart.ds:.1f}）")

        if matched_strengths:
            reasons.append(f"命中强项：{'、'.join(_dedupe(matched_strengths))}")
        if matched_weaknesses:
            reasons.append(f"命中短板：{'、'.join(_dedupe(matched_weaknesses))}")
        if not reasons:
            reasons.append("与个人能力模型基本贴合（中性难度）")

        return PersonalDiffResult(
            ds=chart.ds,
            fit_diff=chart.fit_diff,
            base_diff=base_diff,
            personal_diff=p_diff,
            bias_user=bias_user,
            inflate_bonus=inflate_bonus,
            personal_dividend=dividend,
            layer1_bias=round(layer1_bias, 3),
            layer2_bias=round(layer2_bias, 3),
            dimension_impacts=dimension_impacts,
            tag_impacts=tag_impacts,
            matched_strengths=_dedupe(matched_strengths),
            matched_weaknesses=_dedupe(matched_weaknesses),
            reasons=reasons,
        )

    def explain_chart_fit(
        self,
        chart: CanonicalChart,
        snapshot: PlayerSnapshot,
        profile: PlayerTalentProfile,
    ) -> ChartFitReport:
        """Build a full single-chart diagnostic report combining `ds`, `fit_diff`, and `personal_diff`."""
        pdiff = self.personal_diff(chart, profile)
        score_map = {s.chart_uid: s for s in snapshot.scores}
        existing = score_map.get(chart.chart_uid)

        floor_rating = snapshot.b15_floor if chart.is_new else snapshot.b35_floor
        current_acc = existing.achievement if existing is not None else None
        current_rating = existing.official_rating if existing is not None else None
        in_b50 = bool(
            existing is not None
            and (
                existing.in_b50
                or chart.chart_uid in snapshot.b35_uids
                or chart.chart_uid in snapshot.b15_uids
            )
        )

        # Official Rating gains ALWAYS use official `chart.ds`.
        gains = calc_target_gains(
            chart.ds,
            current_rating,
            floor_rating,
            current_achievement=current_acc,
            min_gain=1,
        )

        reasons = list(pdiff.reasons)
        if existing is not None:
            rank = get_rank_label(existing.achievement)
            reasons.append(f"当前成绩 {existing.achievement:.4f}% ({rank} / {existing.official_rating} 分)")
        else:
            reasons.append("尚未游玩此谱面")

        if gains:
            top_gain = gains[-1]
            reasons.append(f"打到 {top_gain.label} ({top_gain.achievement:.1f}%) 可净涨 +{top_gain.gain} 分")

        if pdiff.personal_dividend >= 0.35:
            verdict = "强力推荐：大众水谱红利与个人强项叠加，体感明显低于官方定数"
        elif pdiff.personal_dividend >= 0.15:
            verdict = "推荐上分：综合体感偏友好，适合作为推分主力"
        elif pdiff.personal_dividend <= -0.25:
            verdict = "谨慎避坑：综合体感高于官方定数，建议先练相关基础再冲"
        elif existing is not None and existing.achievement >= 100.5:
            verdict = "已达成 SSS+：本谱面已拿满 Rating 上限"
        elif not gains:
            verdict = "暂无净涨分空间：当前地板分较高，适合练手而非直接推分"
        else:
            verdict = "中性可选：难度与官方定数接近，按手感正常推进即可"

        return ChartFitReport(
            chart=chart,
            pool=chart.pool_name,
            ds=chart.ds,
            fit_diff=chart.fit_diff,
            personal_diff=pdiff.personal_diff,
            inflate_bonus=pdiff.inflate_bonus,
            personal_bias=pdiff.bias_user,
            personal_dividend=pdiff.personal_dividend,
            current_achievement=current_acc,
            current_rating=current_rating,
            floor_rating=floor_rating,
            in_b50=in_b50,
            dimension_impacts=pdiff.dimension_impacts,
            tag_impacts=pdiff.tag_impacts,
            target_gains=gains,
            verdict=verdict,
            reasons=reasons,
        )


def bpm_high_samples_ok(count: int) -> bool:
    return count >= 2


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


__all__ = [
    "LAYER1_SPECS",
    "MAX_PERSONAL_BIAS",
    "MIN_PERSONAL_BIAS",
    "PersonalDiffResult",
    "PlayerTalentProfile",
    "TalentTreeEngine",
    "is_utage_chart",
]
