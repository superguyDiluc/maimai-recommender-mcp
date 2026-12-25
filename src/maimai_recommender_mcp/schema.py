"""Internal Canonical Schema shared across all adapters, store, and engines.

Design rule:
- Official chart constant `ds` is STRICTLY reserved for real Rating calculation.
- `fit_diff` and `personal_diff` are used ONLY for ranking / difficulty evaluation.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from maimai_recommender_mcp.constants import MAX_DS

ChartType = Literal["sd", "dx"]
DifficultyIndex = Literal[0, 1, 2, 3, 4]
PoolType = Literal["b15", "b35", "all", "auto"]
AggressionLevel = Literal["conservative", "balanced", "aggressive"]
TierRole = Literal["safe", "core", "stretch"]
UserPeerStatus = Literal["in_b50", "played_patchable", "played_low", "unplayed"]

DIFFICULTY_NAMES: dict[int, str] = {
    0: "BASIC",
    1: "ADVANCED",
    2: "EXPERT",
    3: "MASTER",
    4: "Re:MASTER",
}


def make_chart_uid(canonical_song_key: str, chart_type: ChartType, level_index: int) -> str:
    """Build canonical chart UID: `{canonical_song_key}:{sd|dx}:{level_index}`."""
    return f"{canonical_song_key}:{chart_type}:{level_index}"


class ChartNotes(BaseModel):
    """Normalized note counts always represented as `(tap, hold, slide, touch, break)`."""

    model_config = ConfigDict(populate_by_name=True)

    tap: int = Field(default=0, ge=0)
    hold: int = Field(default=0, ge=0)
    slide: int = Field(default=0, ge=0)
    touch: int = Field(default=0, ge=0)
    break_: int = Field(default=0, ge=0, alias="break")

    @computed_field
    @property
    def total_notes(self) -> int:
        return self.tap + self.hold + self.slide + self.touch + self.break_

    @computed_field
    @property
    def tap_ratio(self) -> float:
        total = self.total_notes
        return self.tap / total if total > 0 else 0.0

    @computed_field
    @property
    def hold_ratio(self) -> float:
        total = self.total_notes
        return self.hold / total if total > 0 else 0.0

    @computed_field
    @property
    def slide_ratio(self) -> float:
        total = self.total_notes
        return self.slide / total if total > 0 else 0.0

    @computed_field
    @property
    def touch_ratio(self) -> float:
        total = self.total_notes
        return self.touch / total if total > 0 else 0.0

    @computed_field
    @property
    def hold_touch_ratio(self) -> float:
        total = self.total_notes
        return (self.hold + self.touch) / total if total > 0 else 0.0

    @computed_field
    @property
    def break_ratio(self) -> float:
        total = self.total_notes
        return self.break_ / total if total > 0 else 0.0

    @classmethod
    def from_raw_list(cls, notes: Sequence[int]) -> ChartNotes:
        """Normalize a 4-element SD list or 5-element DX list into `ChartNotes`."""
        if len(notes) == 0:
            return cls()
        if len(notes) == 4:
            tap, hold, slide, brk = notes
            return cls(tap=int(tap), hold=int(hold), slide=int(slide), touch=0, break_=int(brk))
        if len(notes) == 5:
            tap, hold, slide, touch, brk = notes
            return cls(
                tap=int(tap),
                hold=int(hold),
                slide=int(slide),
                touch=int(touch),
                break_=int(brk),
            )
        raise ValueError(f"Expected 0, 4 (SD), or 5 (DX) note counts, got {len(notes)}: {list(notes)}")

    def to_list(self) -> list[int]:
        """Serialize as canonical 5-element list `[tap, hold, slide, touch, break]`."""
        return [self.tap, self.hold, self.slide, self.touch, self.break_]


class CanonicalChart(BaseModel):
    """Unified internal representation of a single maimai DX chart."""

    chart_uid: str
    title: str
    aliases: list[str] = Field(default_factory=list)
    chart_type: ChartType
    level_index: int = Field(ge=0, le=4)
    ds: float = Field(ge=0.0, le=MAX_DS)
    fit_diff: float | None = None
    is_new: bool = False
    is_utage: bool = False
    is_removed: bool = False
    bpm: float | None = None
    notes: ChartNotes = Field(default_factory=ChartNotes)
    global_avg: float | None = None
    std_dev: float | None = None
    cnt: int = Field(default=0, ge=0)
    sss_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    sssp_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    dist: list[float] | None = None
    tags: list[str] = Field(default_factory=list)
    source_ids: dict[str, str] = Field(default_factory=dict)

    artist: str | None = None
    genre: str | None = None
    version: str | None = None
    charter: str | None = None
    level_label: str | None = None

    @property
    def difficulty_name(self) -> str:
        return DIFFICULTY_NAMES.get(self.level_index, str(self.level_index))

    @property
    def inflate_bonus(self) -> float | None:
        if self.fit_diff is None:
            return None
        return round(self.ds - self.fit_diff, 4)

    @property
    def pool_name(self) -> Literal["b15", "b35"]:
        return "b15" if self.is_new else "b35"

    def rank_or_above_rate(self, min_bucket_idx: int) -> float | None:
        """Compute share of records reaching bucket >= `min_bucket_idx` from 14-bucket `dist`.

        Diving-Fish bucket order: 0:D, 1:C, 2:B, 3:BB, 4:BBB, 5:A, 6:AA, 7:AAA,
        8:S, 9:S+, 10:SS, 11:SS+, 12:SSS, 13:SSS+.
        """
        if not self.dist or len(self.dist) < 14:
            return None
        total = sum(float(x) for x in self.dist[:14] if x is not None and x > 0)
        if total <= 0.0:
            return None
        idx = max(0, min(14, int(min_bucket_idx)))
        hit = sum(float(x) for x in self.dist[idx:14] if x is not None and x > 0)
        return max(0.0, min(1.0, hit / total))


class CanonicalScore(BaseModel):
    """Unified internal representation of a single player's score on a chart."""

    chart_uid: str
    achievement: float = Field(ge=0.0, le=101.0001)
    dx_score: int = Field(default=0, ge=0)
    fc: str | None = None
    fs: str | None = None
    official_rating: int = Field(default=0, ge=0)
    source: str = "diving_fish"
    synced_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    is_b15: bool = False
    in_b50: bool = False


class PlayerSnapshot(BaseModel):
    """Persisted snapshot of a player's latest synced scores and B50 breakdown."""

    account_key: str
    source: str
    display_name: str | None = None
    total_rating: int = Field(default=0, ge=0)
    b35_rating: int = Field(default=0, ge=0)
    b15_rating: int = Field(default=0, ge=0)
    b35_floor: int = Field(default=0, ge=0)
    b15_floor: int = Field(default=0, ge=0)
    scores: list[CanonicalScore] = Field(default_factory=list)
    b35_uids: list[str] = Field(default_factory=list)
    b15_uids: list[str] = Field(default_factory=list)
    is_full_records: bool = False
    synced_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RatingGainTarget(BaseModel):
    """Exact official-`ds` rating gain for reaching a target achievement line."""

    label: str
    achievement: float
    rating: int
    gain: int
    acc_delta: float | None = None


class TalentDimension(BaseModel):
    """One axis of the player core talent tree."""

    key: str
    label: str
    score: float = Field(ge=0.0, le=100.0)
    overperform_mean: float = 0.0
    bias: float = Field(default=0.0, ge=-0.8, le=0.8)
    sample_count: int = Field(default=0, ge=0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    description: str = ""


class TalentTreeReport(BaseModel):
    """Full output of the player talent tree engine."""

    account_key: str
    total_rating: int = 0
    b35_rating: int = 0
    b15_rating: int = 0
    b35_floor: int = 0
    b15_floor: int = 0
    b35_count: int = Field(default=0, ge=0)
    b15_count: int = Field(default=0, ge=0)
    b35_empty_slots: int = Field(default=0, ge=0)
    b15_empty_slots: int = Field(default=0, ge=0)
    effective_pool: PoolType | None = None
    slot_fill_notice: str | None = None
    b35_median: float = 0.0
    b15_median: float = 0.0
    top15_avg_ds: float = 0.0
    avg_fit_diff: float | None = None
    sample_scores_count: int = 0
    dimensions: list[TalentDimension] = Field(default_factory=list)
    tag_biases: dict[str, float] = Field(default_factory=dict)
    tag_samples: dict[str, int] = Field(default_factory=dict)
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    radar_svg: str | None = None
    notes: list[str] = Field(default_factory=list)


class TierChartRecommendation(BaseModel):
    """Single recommended chart inside a 0.1 `ds` tier."""

    chart_uid: str
    title: str
    chart_type: ChartType
    level_index: int = Field(ge=0, le=4)
    is_new: bool = False
    pool: Literal["b15", "b35"]
    ds: float
    fit_diff: float | None = None
    personal_diff: float
    inflate_bonus: float = 0.0
    personal_bias: float = 0.0
    personal_dividend: float = 0.0
    current_achievement: float | None = None
    current_rating: int | None = None
    is_patch: bool = False
    cnt: int = 0
    sss_rate: float | None = None
    sssp_rate: float | None = None
    peer_freq: float | None = None
    peer_median_acc: float | None = None
    matched_strengths: list[str] = Field(default_factory=list)
    matched_weaknesses: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    target_gains: list[RatingGainTarget] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class DsTierGroup(BaseModel):
    """Recommendations grouped under a single 0.1 official `ds` bucket."""

    ds: float
    role: TierRole
    role_label: str = ""
    candidate_pool_size: int = 0
    recommendations: list[TierChartRecommendation] = Field(default_factory=list)


class TierRecommendationReport(BaseModel):
    """Full output of the 0.1-tier two-stage recall & rerank recommender."""

    account_key: str
    strategy: Literal["auto", "custom"]
    focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all"
    aggression: AggressionLevel = "balanced"
    current_rating: int = 0
    goal_rating: int | None = None
    stage_target_rating: int | None = None
    stage_notice: str | None = None
    b35_floor: int = 0
    b15_floor: int = 0
    b35_count: int = Field(default=0, ge=0)
    b15_count: int = Field(default=0, ge=0)
    b35_empty_slots: int = Field(default=0, ge=0)
    b15_empty_slots: int = Field(default=0, ge=0)
    ds_min: float
    ds_max: float
    pool: PoolType = "auto"
    effective_pool: PoolType | None = None
    slot_fill_notice: str | None = None
    tiers: list[DsTierGroup] = Field(default_factory=list)
    total_recommendations: int = 0
    notes: list[str] = Field(default_factory=list)


class PeerB50Entry(BaseModel):
    """Single frequent chart entry in a peer-rating B50 reference list."""

    chart_uid: str
    title: str
    chart_type: ChartType
    level_index: int = Field(ge=0, le=4)
    pool: Literal["b15", "b35"]
    ds: float
    fit_diff: float | None = None
    freq: float = Field(ge=0.0, le=1.0)
    source_layer: Literal["L1", "L2", "L3", "hybrid"] = "L1"
    sample_count: int = Field(default=0, ge=0)
    median_acc: float | None = None
    sss_rate: float | None = None
    sssp_rate: float | None = None
    user_status: UserPeerStatus = "unplayed"
    user_achievement: float | None = None
    user_rating: int | None = None
    target_gains: list[RatingGainTarget] = Field(default_factory=list)


class PeerB50Report(BaseModel):
    """Aggregated high-frequency B35 + B15 reference for a target Rating bucket."""

    account_key: str
    target_bucket: str
    source_layers_used: list[str] = Field(default_factory=list)
    peer_group_count: int = 0
    snapshot_sample_size: int = 0
    b35_entries: list[PeerB50Entry] = Field(default_factory=list)
    b15_entries: list[PeerB50Entry] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ChartFitReport(BaseModel):
    """Deep single-chart diagnostic report combining `ds`, `fit_diff`, and `personal_diff`."""

    chart: CanonicalChart
    pool: Literal["b15", "b35"]
    ds: float
    fit_diff: float | None = None
    personal_diff: float
    inflate_bonus: float = 0.0
    personal_bias: float = 0.0
    personal_dividend: float = 0.0
    current_achievement: float | None = None
    current_rating: int | None = None
    floor_rating: int = 0
    in_b50: bool = False
    dimension_impacts: dict[str, float] = Field(default_factory=dict)
    tag_impacts: dict[str, float] = Field(default_factory=dict)
    target_gains: list[RatingGainTarget] = Field(default_factory=list)
    verdict: str = ""
    reasons: list[str] = Field(default_factory=list)


class PeerGroupMember(BaseModel):
    """Configured L2 public benchmark player stored in SQLite."""

    peer_id: str
    provider: str
    account: str
    note: str = ""
    last_rating: int | None = None
    updated_at: datetime | None = None


class UserPrefs(BaseModel):
    """Per-account blacklists and customizable tier-recommender parameters."""

    account_key: str
    blocked_charts: list[str] = Field(default_factory=list)
    blocked_tags: list[str] = Field(default_factory=list)
    custom_params: dict[str, Any] = Field(default_factory=dict)


class Playlist(BaseModel):
    """Saved arcade push playlist and per-chart check-off status."""

    id: str
    account_key: str
    name: str
    chart_uids: list[str] = Field(default_factory=list)
    status: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


__all__ = [
    "AggressionLevel",
    "CanonicalChart",
    "CanonicalScore",
    "ChartFitReport",
    "ChartNotes",
    "ChartType",
    "DIFFICULTY_NAMES",
    "DifficultyIndex",
    "DsTierGroup",
    "PeerB50Entry",
    "PeerB50Report",
    "PeerGroupMember",
    "PlayerSnapshot",
    "Playlist",
    "PoolType",
    "RatingGainTarget",
    "TalentDimension",
    "TalentTreeReport",
    "TierChartRecommendation",
    "TierRecommendationReport",
    "TierRole",
    "UserPeerStatus",
    "UserPrefs",
    "make_chart_uid",
]
