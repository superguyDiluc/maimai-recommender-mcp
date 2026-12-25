"""Player 7-axis talent tree, Layer 2 tag biases, and `personal_diff` engine.

Remediation design (R-01 ~ R-05):
- Conditional percentile `[P50, P90]` affinities per `ds` bracket (with SD/DX split
  for `hold_touch` and accurate `绝赞密度 (Break)` semantics). Charts below P50 get
  affinity 0.0 while still participating in player baselines as the control group.
- One-sided Gaussian level-fit weight `w_level(c)` (sigma = 0.8) relative to player
  main anchor `d_main` to eliminate low-level farming pollution.
- Dual orthogonal signals: per-bracket centered `RelativeOP` + main-bracket B50
  log-enrichment, resolving the pure-specialist paradox.
- B50-only positive-affinity traction: preserves full positive bias (> 0) and
  attenuates negative bias by 0.25x when `not snapshot.is_full_records`.
- Continuous soft-triplet BPM profile (dynamic catalog P20/P50/P80 anchors) with
  `w_L + w_M + w_H == 1.0` and Plan A 7-axis radar (`bpm_fast` & `bpm_slow_mid`).
- Confidence-weighted Layer 1 + Layer 2 fusion (no double counting; overlapping
  tags downweighted to 0.5x inside L2).

STRICT DESIGN RULE:
- Official `ds` is used ONLY for real Rating calculation via `data.rating`.
- `personal_diff` is used ONLY for ranking, difficulty evaluation, and explanations.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median

from maimai_recommender_mcp.data.rating import (
    B15_SIZE,
    B35_SIZE,
    calc_target_gains,
    get_rank_label,
)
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

LEVEL_FIT_SIGMA = 0.8
MIN_BRACKET_BASELINE_SAMPLES = 4
MIN_BRACKET_QUANTILE_SAMPLES = 8
MIN_TYPE_QUANTILE_SAMPLES = 6
MIN_BPM_ANCHOR_SAMPLES = 10

B50_ONLY_NEGATIVE_SCALE = 0.25
PERF_SIGNAL_WEIGHT = 0.75
ENRICH_SIGNAL_WEIGHT = 0.50
ENRICH_EPS = 0.05
ENRICH_PRIOR_STRENGTH = 6.0

RATIO_SPREAD_EPS = 0.005
NOTES_SPREAD_EPS = 20.0

DEFAULT_BPM_ANCHORS: tuple[float, float, float] = (140.0, 170.0, 200.0)

NOTE_DIM_KEYS: tuple[str, ...] = ("tap", "slide", "hold_touch", "break", "notes")
BPM_DIM_KEYS: tuple[str, ...] = ("bpm_fast", "bpm_slow_mid")
ALL_DIM_KEYS: tuple[str, ...] = NOTE_DIM_KEYS + BPM_DIM_KEYS

# 7 universal Layer 1 dimension definitions (Plan A).
LAYER1_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("tap", "点击底力 (Tap)", "点击", "同定数段高 Tap 占比谱面的相对表现与富集度"),
    ("slide", "星星滑键 (Slide)", "星星", "同定数段高 Slide 占比谱面的相对表现与富集度"),
    ("hold_touch", "长条触控 (Hold/Touch)", "长条触控", "SD 按 hold_ratio、DX 按 hold_touch_ratio 独立分位数标准化"),
    ("break", "绝赞密度 (Break)", "绝赞密度", "同定数段高绝赞占比（绝赞海 / 单颗容错更高）谱面的相对表现"),
    ("notes", "耐力物量 (Notes)", "耐力物量", "同定数段相对高总物量谱面的持久力表现（解除定数共线性）"),
    ("bpm_fast", "高速爆发 (Fast BPM)", "高速爆发", "基于曲库 P20/P50/P80 动态平滑三区的高速区间爆发表现"),
    ("bpm_slow_mid", "低中速控准 (Slow/Mid BPM)", "低中速控准", "覆盖低速控准与主流中速区间的连续平滑表现"),
)

_DIMENSION_SHORT_LABELS: dict[str, str] = {key: short for key, _label, short, _desc in LAYER1_SPECS}

# Tags whose semantics directly overlap with Layer 1 universal note attributes.
OVERLAPPING_L1_TAGS: frozenset[str] = frozenset(
    {"星星谱", "高物量", "体力谱", "绝赞段", "键盘谱"}
)

# Realistic fallback [P50, P90] quantiles derived from CN non-utage catalog audit.
_DEFAULT_RATIO_QUANTILES: dict[str, tuple[float, float]] = {
    "tap": (0.73, 0.83),
    "slide": (0.09, 0.16),
    "hold_touch_sd": (0.055, 0.115),
    "hold_touch_dx": (0.13, 0.21),
    "break": (0.039, 0.089),
    "notes": (750.0, 960.0),
}

# Retained for backward-compatible exports/reference.
HIGH_BPM_THRESHOLD = 180.0
LOW_BPM_THRESHOLD = 145.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    """Linearly interpolated percentile for `q` in [0, 1] on a pre-sorted sequence."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    pos = _clamp(q, 0.0, 1.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def ds_bracket(ds: float) -> str:
    """Map official chart constant `ds` into one of the five calibration brackets.

    Separates Basic/Advanced charts (`<=7.9`) from Lv.8–10 (`8.0-10.9`) so low-difficulty
    filler charts never compress `notes`/`tap`/`slide` quantiles for Lv.8–10 novices.
    """
    if ds < 7.95:
        return "<=7.9"
    if ds < 10.95:
        return "8.0-10.9"
    if ds < 12.95:
        return "11.0-12.9"
    if ds < 13.95:
        return "13.0-13.9"
    return ">=14.0"


def is_utage_chart(chart: CanonicalChart) -> bool:
    """Check canonical `is_utage` flag first, with minimal defensive fallback."""
    if chart.is_utage:
        return True
    if chart.ds <= 0:
        return True
    if chart.genre and "宴" in chart.genre:
        return True
    if chart.level_label and "宴" in chart.level_label:
        return True
    return False


def bpm_soft_triplet_weights(
    bpm: float | None,
    anchors: tuple[float, float, float] = DEFAULT_BPM_ANCHORS,
) -> tuple[float, float, float]:
    """Return continuous soft-triplet weights `(w_L, w_M, w_H)` summing to 1.0 for every `bpm > 0`."""
    if bpm is None or bpm <= 0:
        return 0.0, 0.0, 0.0
    b_l, b_m, b_h = anchors
    if b_l >= b_m or b_m >= b_h:
        b_l, b_m, b_h = DEFAULT_BPM_ANCHORS
    if bpm <= b_l:
        return 1.0, 0.0, 0.0
    if bpm < b_m:
        w_l = (b_m - bpm) / (b_m - b_l)
        return w_l, 1.0 - w_l, 0.0
    if bpm < b_h:
        w_h = (bpm - b_m) / (b_h - b_m)
        return 0.0, 1.0 - w_h, w_h
    return 0.0, 0.0, 1.0


def _level_fit_weight(chart_ds: float, d_main: float, *, sigma: float = LEVEL_FIT_SIGMA) -> float:
    """One-sided Gaussian level-fit weight suppressing low-level farming pollution."""
    if d_main <= 0.0 or sigma <= 0.0:
        return 1.0
    deficit = max(0.0, d_main - chart_ds)
    if deficit <= 0.0:
        return 1.0
    return math.exp(-(deficit * deficit) / (2.0 * sigma * sigma))


def _raw_feature_value(chart: CanonicalChart, key: str) -> float | None:
    notes = chart.notes
    total = notes.total_notes
    if total <= 0:
        return None
    if key == "tap":
        return notes.tap_ratio
    if key == "slide":
        return notes.slide_ratio
    if key == "hold_touch":
        # SD charts lack Touch; normalize SD strictly by `hold_ratio` against SD quantiles.
        return notes.hold_ratio if chart.chart_type == "sd" else notes.hold_touch_ratio
    if key == "break":
        return notes.break_ratio
    if key == "notes":
        return float(total)
    return None


def _affinity_from_quantiles(value: float, p50: float, p90: float, eps: float) -> float:
    """Conditional percentile affinity: `clamp((val - P50) / max(P90 - P50, eps), 0, 1)`."""
    return _clamp((value - p50) / max(p90 - p50, eps), 0.0, 1.0)


@dataclass
class CatalogCalibration:
    """Catalog-derived conditional `[P50, P90]` thresholds, BPM anchors, and expected affinities."""

    bracket_quantiles: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    global_quantiles: dict[str, tuple[float, float]] = field(default_factory=dict)
    bpm_anchors: tuple[float, float, float] = DEFAULT_BPM_ANCHORS
    bracket_mean_aff: dict[str, dict[str, float]] = field(default_factory=dict)
    global_mean_aff: dict[str, float] = field(default_factory=dict)
    bracket_mean_bpm_zones: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    global_mean_bpm_zones: tuple[float, float, float] = (0.25, 0.50, 0.25)

    @classmethod
    def from_catalog(cls, charts: Sequence[CanonicalChart]) -> CatalogCalibration:
        """Compute dynamic percentile calibration from non-utage catalog charts."""
        valid = [c for c in charts if not is_utage_chart(c) and not c.is_removed]

        # 1. Dynamic BPM anchors (P20, P50, P80).
        bpms = sorted(float(c.bpm) for c in valid if c.bpm is not None and c.bpm > 0)
        if len(bpms) >= MIN_BPM_ANCHOR_SAMPLES:
            b_l = _percentile(bpms, 0.20)
            b_m = _percentile(bpms, 0.50)
            b_h = _percentile(bpms, 0.80)
            if b_m > b_l + 5.0 and b_h > b_m + 5.0:
                bpm_anchors = (round(b_l, 2), round(b_m, 2), round(b_h, 2))
            else:
                bpm_anchors = DEFAULT_BPM_ANCHORS
        else:
            bpm_anchors = DEFAULT_BPM_ANCHORS

        # 2. Collect raw feature values globally and per ds bracket (+ chart_type split for hold_touch).
        global_vals: dict[str, list[float]] = {
            "tap": [],
            "slide": [],
            "hold_touch_sd": [],
            "hold_touch_dx": [],
            "hold_touch_all": [],
            "break": [],
            "notes": [],
        }
        bracket_vals: dict[tuple[str, str], list[float]] = {}

        for chart in valid:
            brk = ds_bracket(chart.ds)
            for key in NOTE_DIM_KEYS:
                val = _raw_feature_value(chart, key)
                if val is None:
                    continue
                if key == "hold_touch":
                    tkey = "hold_touch_sd" if chart.chart_type == "sd" else "hold_touch_dx"
                    global_vals[tkey].append(val)
                    global_vals["hold_touch_all"].append(val)
                    bracket_vals.setdefault((brk, tkey), []).append(val)
                else:
                    global_vals[key].append(val)
                    bracket_vals.setdefault((brk, key), []).append(val)

        # Global quantiles with graceful fallback to realistic CN catalog defaults.
        global_quantiles: dict[str, tuple[float, float]] = {}
        for key in ("tap", "slide", "break", "notes"):
            vals = sorted(global_vals[key])
            if len(vals) >= 4:
                global_quantiles[key] = (_percentile(vals, 0.50), _percentile(vals, 0.90))
            else:
                global_quantiles[key] = _DEFAULT_RATIO_QUANTILES[key]

        all_ht = sorted(global_vals["hold_touch_all"])
        for tkey in ("hold_touch_sd", "hold_touch_dx"):
            vals = sorted(global_vals[tkey])
            if len(vals) >= 4:
                global_quantiles[tkey] = (_percentile(vals, 0.50), _percentile(vals, 0.90))
            elif len(all_ht) >= 4:
                global_quantiles[tkey] = (_percentile(all_ht, 0.50), _percentile(all_ht, 0.90))
            else:
                global_quantiles[tkey] = _DEFAULT_RATIO_QUANTILES[tkey]

        # Per-bracket quantiles (only kept when sufficiently populated; else falls back to global).
        bracket_quantiles: dict[tuple[str, str], tuple[float, float]] = {}
        for (brk, fkey), raw_list in bracket_vals.items():
            min_n = (
                MIN_TYPE_QUANTILE_SAMPLES
                if fkey in ("hold_touch_sd", "hold_touch_dx")
                else MIN_BRACKET_QUANTILE_SAMPLES
            )
            if len(raw_list) >= min_n:
                s = sorted(raw_list)
                bracket_quantiles[(brk, fkey)] = (_percentile(s, 0.50), _percentile(s, 0.90))

        cal = cls(
            bracket_quantiles=bracket_quantiles,
            global_quantiles=global_quantiles,
            bpm_anchors=bpm_anchors,
        )

        # 3. Compute catalog expected mean affinities per bracket for B50 Enrichment (Signal 2).
        aff_sums_global: dict[str, list[float]] = {k: [] for k in ALL_DIM_KEYS}
        aff_sums_bracket: dict[str, dict[str, list[float]]] = {}
        bpm_z_global: list[tuple[float, float, float]] = []
        bpm_z_bracket: dict[str, list[tuple[float, float, float]]] = {}

        for chart in valid:
            brk = ds_bracket(chart.ds)
            b_entry = aff_sums_bracket.setdefault(brk, {k: [] for k in ALL_DIM_KEYS})
            affs = cal.note_affinities(chart)
            if chart.notes.total_notes > 0:
                for k, v in affs.items():
                    aff_sums_global[k].append(v)
                    b_entry[k].append(v)
            if chart.bpm is not None and chart.bpm > 0:
                w_l, w_m, w_h = bpm_soft_triplet_weights(chart.bpm, bpm_anchors)
                w_slow_mid = w_l + w_m
                aff_sums_global["bpm_fast"].append(w_h)
                aff_sums_global["bpm_slow_mid"].append(w_slow_mid)
                b_entry["bpm_fast"].append(w_h)
                b_entry["bpm_slow_mid"].append(w_slow_mid)
                bpm_z_global.append((w_l, w_m, w_h))
                bpm_z_bracket.setdefault(brk, []).append((w_l, w_m, w_h))

        for k in ALL_DIM_KEYS:
            vals = aff_sums_global[k]
            cal.global_mean_aff[k] = (
                sum(vals) / len(vals)
                if vals
                else (0.5 if k == "bpm_slow_mid" else 0.25)
            )

        for brk, by_key in aff_sums_bracket.items():
            cal.bracket_mean_aff[brk] = {}
            for k in ALL_DIM_KEYS:
                vals = by_key[k]
                cal.bracket_mean_aff[brk][k] = (
                    sum(vals) / len(vals) if len(vals) >= 4 else cal.global_mean_aff[k]
                )

        if bpm_z_global:
            n = len(bpm_z_global)
            cal.global_mean_bpm_zones = (
                sum(z[0] for z in bpm_z_global) / n,
                sum(z[1] for z in bpm_z_global) / n,
                sum(z[2] for z in bpm_z_global) / n,
            )
        for brk, zlist in bpm_z_bracket.items():
            if len(zlist) >= 4:
                n = len(zlist)
                cal.bracket_mean_bpm_zones[brk] = (
                    sum(z[0] for z in zlist) / n,
                    sum(z[1] for z in zlist) / n,
                    sum(z[2] for z in zlist) / n,
                )
            else:
                cal.bracket_mean_bpm_zones[brk] = cal.global_mean_bpm_zones

        return cal

    def quantiles_for(self, chart: CanonicalChart, key: str) -> tuple[float, float]:
        brk = ds_bracket(chart.ds)
        fkey = (
            ("hold_touch_sd" if chart.chart_type == "sd" else "hold_touch_dx")
            if key == "hold_touch"
            else key
        )
        pair = self.bracket_quantiles.get((brk, fkey))
        if pair is not None:
            return pair
        return self.global_quantiles.get(fkey, _DEFAULT_RATIO_QUANTILES[fkey])

    def affinity(self, chart: CanonicalChart, key: str) -> float:
        val = _raw_feature_value(chart, key)
        if val is None:
            return 0.0
        p50, p90 = self.quantiles_for(chart, key)
        eps = NOTES_SPREAD_EPS if key == "notes" else RATIO_SPREAD_EPS
        return _affinity_from_quantiles(val, p50, p90, eps)

    def note_affinities(self, chart: CanonicalChart) -> dict[str, float]:
        if chart.notes.total_notes <= 0:
            return {k: 0.0 for k in NOTE_DIM_KEYS}
        return {k: self.affinity(chart, k) for k in NOTE_DIM_KEYS}

    def bpm_weights(self, chart: CanonicalChart) -> tuple[float, float, float]:
        return bpm_soft_triplet_weights(chart.bpm, self.bpm_anchors)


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


def _enrichment_op(b50_aff: float, cat_aff: float, total_w: float) -> float:
    """Sample-shrunk symmetric log-odds enrichment of B50 style affinity vs catalog baseline.

    Using log-odds difference avoids base-rate ceiling bias between rarer attributes
    (e.g. Slide ~0.25) and higher-base-rate attributes (e.g. Slow/Mid BPM ~0.60),
    while remaining exactly 0.0 when `b50_aff == cat_aff`.
    """
    if total_w <= 0.0:
        return 0.0
    p_b50 = _clamp(b50_aff, 0.0, 1.0)
    p_cat = _clamp(cat_aff, 0.0, 1.0)
    logit_b50 = math.log((p_b50 + ENRICH_EPS) / (1.0 - p_b50 + ENRICH_EPS))
    logit_cat = math.log((p_cat + ENRICH_EPS) / (1.0 - p_cat + ENRICH_EPS))
    shrink = total_w / (total_w + ENRICH_PRIOR_STRENGTH)
    return _clamp((logit_b50 - logit_cat) * 0.50 * shrink, -2.0, 2.0)


def _op_to_score(overperform_shrunk: float) -> float:
    return round(_clamp(50.0 + overperform_shrunk * 25.0, 0.0, 100.0), 1)


def _op_to_bias(overperform_shrunk: float, *, max_abs: float = 0.5) -> float:
    return round(_clamp(overperform_shrunk * 0.35, -max_abs, max_abs), 3)


def format_slot_fill_notice(
    *,
    b35_count: int,
    b15_count: int,
    b35_floor: int,
    b15_floor: int,
    current_rating: int = 0,
    target_rating: int | None = None,
) -> str | None:
    """Build actionable empty-slot Rating gain notice without downgrading pool floors."""
    b35_empty = max(0, B35_SIZE - b35_count)
    b15_empty = max(0, B15_SIZE - b15_count)
    if b35_empty == 0 and b15_empty == 0:
        return None

    parts: list[str] = []
    direct_gain = 0
    if b35_empty > 0:
        est = b35_floor if b35_floor > 0 else b15_floor
        if est > 0:
            gain_b35 = b35_empty * est
            direct_gain += gain_b35
            parts.append(f"B35 剩余 {b35_empty} 空槽（按当前地板 {est} 补齐约 +{gain_b35} 分）")
        else:
            parts.append(f"B35 剩余 {b35_empty} 空槽（当前暂无基准分）")
    if b15_empty > 0:
        est = b15_floor if b15_floor > 0 else b35_floor
        if est > 0:
            gain_b15 = b15_empty * est
            direct_gain += gain_b15
            parts.append(f"B15 剩余 {b15_empty} 空槽（按当前地板 {est} 补齐约 +{gain_b15} 分）")
        else:
            parts.append(f"B15 剩余 {b15_empty} 空槽（当前暂无基准分）")

    notice = "空槽提醒：" + "；".join(parts)
    total_empty = b35_empty + b15_empty
    if direct_gain > 0 and b35_empty > 0 and b15_empty > 0:
        notice += f"，合计直接收益约 +{direct_gain} 分"
    if target_rating is not None and target_rating > current_rating and total_empty > 0:
        needed = target_rating - current_rating
        per_slot_avg = math.ceil(needed / total_empty)
        notice += f"；若仅靠填满这 {total_empty} 个空槽达成目标 {target_rating}，需槽位均分 ≥ {per_slot_avg} 分"
    notice += "（推荐锚点仍保持当前已打曲目最低分，不降级推水歌）。"
    return notice


def split_b50_scores(
    snapshot: PlayerSnapshot,
    charts_by_uid: Mapping[str, CanonicalChart],
) -> tuple[list[CanonicalScore], list[CanonicalScore]]:
    """Split a player snapshot into `(b35_scores, b15_scores)` without duplicating entries."""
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
        b35_scores = sorted(b35_scores, key=lambda x: x.official_rating, reverse=True)[:B35_SIZE]
        b15_scores = sorted(b15_scores, key=lambda x: x.official_rating, reverse=True)[:B15_SIZE]
    return b35_scores, b15_scores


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
    calibration: CatalogCalibration = field(default_factory=CatalogCalibration)
    dimension_biases: dict[str, float] = field(default_factory=dict)
    bpm_high_bias: float = 0.0
    bpm_mid_bias: float = 0.0
    bpm_low_bias: float = 0.0
    bpm_high_samples: int = 0
    bpm_mid_samples: int = 0
    bpm_low_samples: int = 0
    tag_biases: dict[str, float] = field(default_factory=dict)
    tag_samples: dict[str, int] = field(default_factory=dict)
    d_main: float = 0.0
    b35_mean_ds: float = 0.0
    b15_mean_ds: float = 0.0
    b35_mean_fit_diff: float | None = None
    b15_mean_fit_diff: float | None = None
    is_full_records: bool = False


class TalentTreeEngine:
    """Computes B50 diagnostics, 7-axis talent radar, tag biases, and `personal_diff`."""

    def __init__(
        self,
        *,
        dim_prior_strength: float = 4.0,
        tag_prior_strength: float = 3.5,
        min_affinity_weight: float = 0.2,
        std_dev_floor: float = DEFAULT_STD_DEV_FLOOR,
        max_axis_bias: float = 0.5,
        max_tag_bias: float = 0.4,
        level_fit_sigma: float = LEVEL_FIT_SIGMA,
        b50_only_negative_scale: float = B50_ONLY_NEGATIVE_SCALE,
    ) -> None:
        self.dim_prior_strength = dim_prior_strength
        self.tag_prior_strength = tag_prior_strength
        self.min_affinity_weight = min_affinity_weight
        self.std_dev_floor = std_dev_floor
        self.max_axis_bias = max_axis_bias
        self.max_tag_bias = max_tag_bias
        self.level_fit_sigma = level_fit_sigma
        self.b50_only_negative_scale = b50_only_negative_scale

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
        return split_b50_scores(snapshot, charts_by_uid)

    def build_profile(
        self,
        snapshot: PlayerSnapshot,
        charts: Mapping[str, CanonicalChart] | Sequence[CanonicalChart],
    ) -> PlayerTalentProfile:
        """Build full `PlayerTalentProfile` (including 7-axis `TalentTreeReport`)."""
        charts_by_uid: Mapping[str, CanonicalChart] = (
            charts if isinstance(charts, Mapping) else {c.chart_uid: c for c in charts}
        )
        calibration = CatalogCalibration.from_catalog(list(charts_by_uid.values()))

        # --------------------------------------------------------------
        # 1. B50 Structure Diagnostics & Empty Slots (No Floor Downgrade)
        # --------------------------------------------------------------
        b35_scores, b15_scores = self._split_b50(snapshot, charts_by_uid)
        b35_count = len(b35_scores)
        b15_count = len(b15_scores)
        b35_empty_slots = max(0, B35_SIZE - b35_count)
        b15_empty_slots = max(0, B15_SIZE - b15_count)

        b35_ratings = sorted((s.official_rating for s in b35_scores), reverse=True)
        b15_ratings = sorted((s.official_rating for s in b15_scores), reverse=True)

        b35_rating = snapshot.b35_rating or sum(b35_ratings)
        b15_rating = snapshot.b15_rating or sum(b15_ratings)
        total_rating = snapshot.total_rating or (b35_rating + b15_rating)

        # Never downgrade floor to 0 when B35/B15 has empty slots.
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
        b35_mean_fit = round(sum(b35_fit_vals) / len(b35_fit_vals), 2) if b35_fit_vals else None
        b15_mean_fit = round(sum(b15_fit_vals) / len(b15_fit_vals), 2) if b15_fit_vals else None

        all_b50_scores = sorted(
            b35_scores + b15_scores,
            key=lambda s: s.official_rating,
            reverse=True,
        )
        all_b50_ds = b35_ds_vals + b15_ds_vals
        # Player main anchor `d_main` = mean `ds` of player's B50 (suppresses low-level farming).
        d_main = round(sum(all_b50_ds) / len(all_b50_ds), 3) if all_b50_ds else 0.0

        top15_ds_vals = [
            charts_by_uid[s.chart_uid].ds
            for s in all_b50_scores[:15]
            if s.chart_uid in charts_by_uid and not is_utage_chart(charts_by_uid[s.chart_uid])
        ]
        if top15_ds_vals:
            top15_avg_ds = round(sum(top15_ds_vals) / len(top15_ds_vals), 2)
        else:
            top15_avg_ds = (
                round(d_main, 2)
                if d_main > 0
                else (round((total_rating / 50.0) / 22.0 + 1.4, 2) if total_rating > 0 else 0.0)
            )

        all_fit_vals = b35_fit_vals + b15_fit_vals
        avg_fit_diff = round(sum(all_fit_vals) / len(all_fit_vals), 2) if all_fit_vals else None

        slot_fill_notice = format_slot_fill_notice(
            b35_count=b35_count,
            b15_count=b15_count,
            b35_floor=b35_floor,
            b15_floor=b15_floor,
            current_rating=total_rating,
        )

        notes: list[str] = []
        if b35_scores and b15_scores:
            b35_avg_r = b35_rating / max(b35_count, 1)
            b15_avg_r = b15_rating / max(b15_count, 1)
            gap = b35_avg_r - b15_avg_r
            notes.append(
                f"B35 均值 {b35_avg_r:.1f}（{b35_count}/{B35_SIZE}｜地板 {b35_floor} / 中位 {b35_median:.0f} / 均定数 {b35_mean_ds:.2f}"
                + (f" / 均拟合 {b35_mean_fit:.2f}" if b35_mean_fit is not None else "")
                + "）"
            )
            notes.append(
                f"B15 均值 {b15_avg_r:.1f}（{b15_count}/{B15_SIZE}｜地板 {b15_floor} / 中位 {b15_median:.0f} / 均定数 {b15_mean_ds:.2f}"
                + (f" / 均拟合 {b15_mean_fit:.2f}" if b15_mean_fit is not None else "")
                + "）"
            )
            if gap >= 5.0:
                notes.append(f"B15 明显落后 B35（单曲均分低 {gap:.1f} 分），优先补 B15 新歌性价比最高。")
            elif gap <= -5.0:
                notes.append(f"B35 明显落后 B15（单曲均分低 {-gap:.1f} 分），建议回补老歌稳定抬地板。")
            else:
                notes.append(f"B35 与 B15 结构均衡（单曲均分差 {abs(gap):.1f} 分），双池均可同步推分。")

        if slot_fill_notice:
            notes.append(slot_fill_notice)

        is_full_records = bool(snapshot.is_full_records)
        neg_scale = 1.0 if is_full_records else self.b50_only_negative_scale
        if not is_full_records:
            notes.append(
                "当前为 B50-only 模式：仅基于最佳 50 首样本启用优势牵引"
                f"（负向弱项偏移已衰减至 {self.b50_only_negative_scale:.2f}x，避免因缺少非 B50 样本误伤好谱）；"
                "如需完整双边短板诊断与 B50 外补分挖掘，可启用全量历史成绩模式（可选/后续规划）。"
            )

        # R-13: detect version-transition drift between local score pool flag and catalog `is_new`.
        pool_mismatch_count = sum(
            1
            for s in snapshot.scores
            if (c := charts_by_uid.get(s.chart_uid)) is not None
            and not is_utage_chart(c)
            and not c.is_removed
            and s.is_b15 != c.is_new
        )
        if pool_mismatch_count > 0:
            notes.append(
                f"检测到换代池归属变化（有 {pool_mismatch_count} 条本地成绩的 B15/B35 标记与最新曲库 `is_new` 不一致），"
                "建议重新调用 `sync_player_data` 同步以对齐最新分池。"
            )

        # --------------------------------------------------------------
        # 2. Per-Bracket Player Baseline Centering (with level-fit weight)
        # --------------------------------------------------------------
        scored_items: list[tuple[CanonicalScore, CanonicalChart, float, float, float, str]] = []
        global_w_sum = 0.0
        global_op_sum = 0.0
        bracket_stats: dict[str, tuple[float, float, int]] = {}

        for score in snapshot.scores:
            chart = charts_by_uid.get(score.chart_uid)
            if chart is None or is_utage_chart(chart) or chart.is_removed:
                continue
            op = self.compute_overperform(score, chart)
            if op is None:
                continue
            reliability = _clamp(chart.cnt / 50.0, 0.25, 1.0) if chart.cnt > 0 else 1.0
            w_level = _level_fit_weight(chart.ds, d_main, sigma=self.level_fit_sigma)
            base_w = w_level * reliability
            brk = ds_bracket(chart.ds)

            scored_items.append((score, chart, op, reliability, w_level, brk))
            global_w_sum += base_w
            global_op_sum += base_w * op
            prev_w, prev_op, prev_cnt = bracket_stats.get(brk, (0.0, 0.0, 0))
            bracket_stats[brk] = (prev_w + base_w, prev_op + base_w * op, prev_cnt + 1)

        global_baseline = (global_op_sum / global_w_sum) if global_w_sum > 0.0 else 0.0
        bracket_baselines: dict[str, float] = {}
        for brk, (bw, bop, bcnt) in bracket_stats.items():
            if bcnt >= MIN_BRACKET_BASELINE_SAMPLES and bw > 0.0:
                bracket_baselines[brk] = bop / bw
            else:
                bracket_baselines[brk] = global_baseline

        # --------------------------------------------------------------
        # 3. Signal 1: Level-Fit & Centered RelativeOP (Layer 1 + Layer 2)
        # --------------------------------------------------------------
        dim_pairs: dict[str, list[tuple[float, float]]] = {k: [] for k in ALL_DIM_KEYS}
        bpm_l_pairs: list[tuple[float, float]] = []
        bpm_m_pairs: list[tuple[float, float]] = []
        bpm_h_pairs: list[tuple[float, float]] = []
        tag_pairs: dict[str, list[tuple[float, float]]] = {}

        for _score, chart, op, reliability, w_level, brk in scored_items:
            rel_op = op - bracket_baselines.get(brk, global_baseline)
            base_w = w_level * reliability

            note_affs = calibration.note_affinities(chart)
            for key, aff in note_affs.items():
                if aff >= self.min_affinity_weight:
                    dim_pairs[key].append((aff * base_w, rel_op))

            if chart.bpm is not None and chart.bpm > 0:
                w_l, w_m, w_h = calibration.bpm_weights(chart)
                if w_l > 0.0:
                    bpm_l_pairs.append((w_l * base_w, rel_op))
                if w_m > 0.0:
                    bpm_m_pairs.append((w_m * base_w, rel_op))
                if w_h > 0.0:
                    bpm_h_pairs.append((w_h * base_w, rel_op))

                # Plan A radar axes: sample_count strictly matches charts contributing to each axis.
                if w_h >= self.min_affinity_weight:
                    dim_pairs["bpm_fast"].append((w_h * base_w, rel_op))
                w_slow_mid = w_l + w_m
                if w_slow_mid >= self.min_affinity_weight:
                    dim_pairs["bpm_slow_mid"].append((w_slow_mid * base_w, rel_op))

            for tag in chart.tags:
                clean_tag = tag.strip()
                if not clean_tag:
                    continue
                tag_pairs.setdefault(clean_tag, []).append((base_w, rel_op))

        # --------------------------------------------------------------
        # 4. Signal 2: Main-Bracket B50 Enrichment (level-fit weighted)
        # --------------------------------------------------------------
        b50_note_w = 0.0
        b50_note_aff_sum: dict[str, float] = {k: 0.0 for k in NOTE_DIM_KEYS}
        b50_note_brk_w: dict[str, float] = {}

        b50_bpm_w = 0.0
        b50_bpm_aff_sum = {"bpm_fast": 0.0, "bpm_slow_mid": 0.0}
        b50_bpm_z_sum = [0.0, 0.0, 0.0]
        b50_bpm_brk_w: dict[str, float] = {}

        for score in all_b50_scores:
            chart = charts_by_uid.get(score.chart_uid)
            if chart is None or is_utage_chart(chart):
                continue
            w_lvl = _level_fit_weight(chart.ds, d_main, sigma=self.level_fit_sigma)
            brk = ds_bracket(chart.ds)

            if chart.notes.total_notes > 0:
                affs = calibration.note_affinities(chart)
                b50_note_w += w_lvl
                b50_note_brk_w[brk] = b50_note_brk_w.get(brk, 0.0) + w_lvl
                for k, v in affs.items():
                    b50_note_aff_sum[k] += w_lvl * v

            if chart.bpm is not None and chart.bpm > 0:
                w_l, w_m, w_h = calibration.bpm_weights(chart)
                b50_bpm_w += w_lvl
                b50_bpm_brk_w[brk] = b50_bpm_brk_w.get(brk, 0.0) + w_lvl
                b50_bpm_aff_sum["bpm_fast"] += w_lvl * w_h
                b50_bpm_aff_sum["bpm_slow_mid"] += w_lvl * (w_l + w_m)
                b50_bpm_z_sum[0] += w_lvl * w_l
                b50_bpm_z_sum[1] += w_lvl * w_m
                b50_bpm_z_sum[2] += w_lvl * w_h

        def _expected_cat_aff(key: str, brk_weights: Mapping[str, float], total_w: float) -> float:
            if total_w <= 0.0:
                return calibration.global_mean_aff.get(key, 0.25)
            acc = 0.0
            for brk, bw in brk_weights.items():
                cat_map = calibration.bracket_mean_aff.get(brk)
                cat_val = (
                    cat_map.get(key, calibration.global_mean_aff.get(key, 0.25))
                    if cat_map is not None
                    else calibration.global_mean_aff.get(key, 0.25)
                )
                acc += bw * cat_val
            return acc / total_w

        def _expected_cat_bpm_zones() -> tuple[float, float, float]:
            if b50_bpm_w <= 0.0:
                return calibration.global_mean_bpm_zones
            zl = zm = zh = 0.0
            for brk, bw in b50_bpm_brk_w.items():
                c_l, c_m, c_h = calibration.bracket_mean_bpm_zones.get(
                    brk, calibration.global_mean_bpm_zones
                )
                zl += bw * c_l
                zm += bw * c_m
                zh += bw * c_h
            return zl / b50_bpm_w, zm / b50_bpm_w, zh / b50_bpm_w

        perf_weight = 1.0 if is_full_records else PERF_SIGNAL_WEIGHT
        enrich_weight = 0.25 if is_full_records else ENRICH_SIGNAL_WEIGHT

        def _combine_dual(perf_op: float, enrich_op: float) -> float:
            raw = perf_weight * perf_op + enrich_weight * enrich_op
            return raw if raw >= 0.0 else raw * neg_scale

        # Soft-triplet BPM zone biases for continuous `personal_diff` interpolation.
        cat_zl, cat_zm, cat_zh = _expected_cat_bpm_zones()
        l_perf, _l_conf, _l_w, l_cnt = _weighted_shrunk_mean(
            bpm_l_pairs, prior_strength=self.dim_prior_strength
        )
        m_perf, _m_conf, _m_w, m_cnt = _weighted_shrunk_mean(
            bpm_m_pairs, prior_strength=self.dim_prior_strength
        )
        h_perf, _h_conf, _h_w, h_cnt = _weighted_shrunk_mean(
            bpm_h_pairs, prior_strength=self.dim_prior_strength
        )
        l_enrich = (
            _enrichment_op(b50_bpm_z_sum[0] / b50_bpm_w, cat_zl, b50_bpm_w)
            if b50_bpm_w > 0.0
            else 0.0
        )
        m_enrich = (
            _enrichment_op(b50_bpm_z_sum[1] / b50_bpm_w, cat_zm, b50_bpm_w)
            if b50_bpm_w > 0.0
            else 0.0
        )
        h_enrich = (
            _enrichment_op(b50_bpm_z_sum[2] / b50_bpm_w, cat_zh, b50_bpm_w)
            if b50_bpm_w > 0.0
            else 0.0
        )
        bpm_low_bias = _op_to_bias(_combine_dual(l_perf, l_enrich), max_abs=self.max_axis_bias)
        bpm_mid_bias = _op_to_bias(_combine_dual(m_perf, m_enrich), max_abs=self.max_axis_bias)
        bpm_high_bias = _op_to_bias(_combine_dual(h_perf, h_enrich), max_abs=self.max_axis_bias)

        # Build the 7 independent TalentDimension axes.
        b_l, b_m, b_h = calibration.bpm_anchors
        dimensions: list[TalentDimension] = []
        dimension_biases: dict[str, float] = {}

        for key, label, _short, desc in LAYER1_SPECS:
            perf_op, perf_conf, _w, cnt = _weighted_shrunk_mean(
                dim_pairs[key], prior_strength=self.dim_prior_strength
            )
            if key in BPM_DIM_KEYS:
                if b50_bpm_w > 0.0:
                    b50_aff = b50_bpm_aff_sum[key] / b50_bpm_w
                    cat_aff = _expected_cat_aff(key, b50_bpm_brk_w, b50_bpm_w)
                    enrich_op = _enrichment_op(b50_aff, cat_aff, b50_bpm_w)
                    enrich_conf = b50_bpm_w / (b50_bpm_w + ENRICH_PRIOR_STRENGTH)
                else:
                    enrich_op = 0.0
                    enrich_conf = 0.0
                detail = f"{desc}（动态锚点 P20={b_l:.0f} / P50={b_m:.0f} / P80={b_h:.0f} BPM）"
            else:
                if b50_note_w > 0.0:
                    b50_aff = b50_note_aff_sum[key] / b50_note_w
                    cat_aff = _expected_cat_aff(key, b50_note_brk_w, b50_note_w)
                    enrich_op = _enrichment_op(b50_aff, cat_aff, b50_note_w)
                    enrich_conf = b50_note_w / (b50_note_w + ENRICH_PRIOR_STRENGTH)
                else:
                    enrich_op = 0.0
                    enrich_conf = 0.0
                detail = desc

            combined_op = _combine_dual(perf_op, enrich_op)
            bias = _op_to_bias(combined_op, max_abs=self.max_axis_bias)
            combined_conf = max(perf_conf, enrich_conf * 0.85) if cnt > 0 else 0.0

            dimension_biases[key] = bias
            dimensions.append(
                TalentDimension(
                    key=key,
                    label=label,
                    score=_op_to_score(combined_op),
                    overperform_mean=round(combined_op, 3),
                    bias=bias,
                    sample_count=cnt,
                    confidence=round(combined_conf, 3),
                    description=detail,
                )
            )

        # Layer 2 tag biases (centered RelativeOP + level-fit weighted, negative attenuated in B50-only).
        tag_biases: dict[str, float] = {}
        tag_samples: dict[str, int] = {}
        for tag, pairs in sorted(tag_pairs.items()):
            mean_op, _conf, _w, cnt = _weighted_shrunk_mean(
                pairs, prior_strength=self.tag_prior_strength
            )
            if cnt <= 0:
                continue
            eff_op = mean_op if mean_op >= 0.0 else mean_op * neg_scale
            tag_biases[tag] = _op_to_bias(eff_op, max_abs=self.max_tag_bias)
            tag_samples[tag] = cnt

        strengths: list[str] = []
        weaknesses: list[str] = []
        for dim in dimensions:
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

        sample_scores_count = len(scored_items)
        if sample_scores_count == 0:
            notes.append(f"当前没有足够的全网统计样本来计算超常表现，{len(dimensions)} 维天赋树已回退到中性基准 50.0。")

        report = TalentTreeReport(
            account_key=snapshot.account_key,
            total_rating=total_rating,
            b35_rating=b35_rating,
            b15_rating=b15_rating,
            b35_floor=b35_floor,
            b15_floor=b15_floor,
            b35_count=b35_count,
            b15_count=b15_count,
            b35_empty_slots=b35_empty_slots,
            b15_empty_slots=b15_empty_slots,
            slot_fill_notice=slot_fill_notice,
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
            calibration=calibration,
            dimension_biases=dimension_biases,
            bpm_high_bias=bpm_high_bias,
            bpm_mid_bias=bpm_mid_bias,
            bpm_low_bias=bpm_low_bias,
            bpm_high_samples=h_cnt,
            bpm_mid_samples=m_cnt,
            bpm_low_samples=l_cnt,
            tag_biases=tag_biases,
            tag_samples=tag_samples,
            d_main=d_main,
            b35_mean_ds=b35_mean_ds,
            b15_mean_ds=b15_mean_ds,
            b35_mean_fit_diff=b35_mean_fit,
            b15_mean_fit_diff=b15_mean_fit,
            is_full_records=is_full_records,
        )

    def personal_diff(
        self,
        chart: CanonicalChart,
        profile: PlayerTalentProfile,
    ) -> PersonalDiffResult:
        """Estimate personal effective difficulty for ranking ONLY (never official rating).

        - Layer 1 uses conditional percentile affinities + continuous soft-triplet BPM interpolation.
        - Layer 2 downweights tags overlapping with Layer 1 to 0.5x.
        - Fusion avoids double counting: `1.0 * L1` without matched tags, else `0.55 * L1 + 0.45 * L2`.
        - Final `bias_user` is strictly clamped to `[-0.8, +0.8]`.
        """
        base_diff = chart.fit_diff if chart.fit_diff is not None else chart.ds
        inflate_bonus = round(chart.ds - base_diff, 3)

        dimension_impacts: dict[str, float] = {}
        matched_strengths: list[str] = []
        matched_weaknesses: list[str] = []

        affinities = profile.calibration.note_affinities(chart)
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

        # Continuous soft-triplet BPM interpolation (w_L + w_M + w_H == 1.0, zero dead zone).
        if chart.bpm is not None and chart.bpm > 0:
            w_l, w_m, w_h = profile.calibration.bpm_weights(chart)
            bpm_impact = (
                w_l * profile.bpm_low_bias
                + w_m * profile.bpm_mid_bias
                + w_h * profile.bpm_high_bias
            )
            fast_impact = w_h * profile.bpm_high_bias
            slow_mid_impact = w_l * profile.bpm_low_bias + w_m * profile.bpm_mid_bias
            if abs(fast_impact) >= 0.005:
                dimension_impacts["bpm_fast"] = round(fast_impact, 3)
            if abs(slow_mid_impact) >= 0.005:
                dimension_impacts["bpm_slow_mid"] = round(slow_mid_impact, 3)
            weight_sum += 1.0
            weighted_bias_sum += bpm_impact
            if fast_impact >= 0.05:
                matched_strengths.append(_DIMENSION_SHORT_LABELS["bpm_fast"])
            elif fast_impact <= -0.05:
                matched_weaknesses.append(_DIMENSION_SHORT_LABELS["bpm_fast"])
            if slow_mid_impact >= 0.05:
                matched_strengths.append(_DIMENSION_SHORT_LABELS["bpm_slow_mid"])
            elif slow_mid_impact <= -0.05:
                matched_weaknesses.append(_DIMENSION_SHORT_LABELS["bpm_slow_mid"])

        denom = max(1.0, weight_sum * 0.5)
        layer1_bias = weighted_bias_sum / denom if denom > 0 else 0.0

        # Layer 2: DXRating community tags (overlapping L1 tags downweighted to 0.5x).
        tag_impacts: dict[str, float] = {}
        tag_weighted_sum = 0.0
        tag_weight_sum = 0.0
        for tag in chart.tags:
            clean_tag = tag.strip()
            if clean_tag in profile.tag_biases:
                tb = profile.tag_biases[clean_tag]
                tw = 0.5 if clean_tag in OVERLAPPING_L1_TAGS else 1.0
                weighted_tb = tb * tw
                if abs(weighted_tb) >= 0.005:
                    tag_impacts[clean_tag] = round(weighted_tb, 3)
                tag_weighted_sum += weighted_tb
                tag_weight_sum += tw
                if tb >= 0.06:
                    matched_strengths.append(clean_tag)
                elif tb <= -0.06:
                    matched_weaknesses.append(clean_tag)

        has_matched_tags = tag_weight_sum > 0.0
        layer2_bias = (tag_weighted_sum / tag_weight_sum) if has_matched_tags else 0.0

        # Confidence-weighted fusion eliminates Layer 1 + Layer 2 double counting;
        # scaling L2 share by min(1.0, tag_weight_sum) ensures a solo overlapping tag
        # (weight 0.5) genuinely receives half share (0.225) instead of canceling out.
        if has_matched_tags:
            l2_share = 0.45 * min(1.0, tag_weight_sum)
            fused_bias = (1.0 - l2_share) * layer1_bias + l2_share * layer2_bias
        else:
            fused_bias = layer1_bias
        bias_user = round(
            _clamp(fused_bias, MIN_PERSONAL_BIAS, MAX_PERSONAL_BIAS),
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
    "ALL_DIM_KEYS",
    "B15_SIZE",
    "B35_SIZE",
    "B50_ONLY_NEGATIVE_SCALE",
    "BPM_DIM_KEYS",
    "CatalogCalibration",
    "DEFAULT_BPM_ANCHORS",
    "LAYER1_SPECS",
    "LEVEL_FIT_SIGMA",
    "MAX_PERSONAL_BIAS",
    "MIN_PERSONAL_BIAS",
    "NOTE_DIM_KEYS",
    "OVERLAPPING_L1_TAGS",
    "PersonalDiffResult",
    "PlayerTalentProfile",
    "TalentTreeEngine",
    "bpm_soft_triplet_weights",
    "ds_bracket",
    "format_slot_fill_notice",
    "is_utage_chart",
    "split_b50_scores",
]
