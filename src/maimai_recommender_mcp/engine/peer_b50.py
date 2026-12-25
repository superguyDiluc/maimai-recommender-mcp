"""Independent Big Feature #2: Peer-rating high-frequency B50 reference engine.

Progressive 3-tier fusion / fallback:
- L2: Aggregated B50 scores from configured `peer_groups` in SQLite.
- L3: Optional static JSON bucket snapshots at `{peer_snapshots_dir}/{low}_{high}.json`.
- L1 fallback (zero-config): Global popular high-rank charts in the target bucket's equivalent `ds` range.

Every entry is annotated against the player's latest persisted `PlayerSnapshot`
with exact official `ds`-based Rating gains.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Literal

from maimai_recommender_mcp.data.rating import (
    B15_SIZE,
    B35_SIZE,
    B50_SIZE,
    MAX_DS,
    SSSP_MULTIPLIER,
    calc_chart_rating,
    calc_target_gains,
)
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.engine.talent_tree import is_utage_chart
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    PeerB50Entry,
    PeerB50Report,
    PlayerSnapshot,
    UserPeerStatus,
)

BUCKET_SIZE = 500
_BUCKET_RE = re.compile(r"^\s*(\d+)\s*[-_~]\s*(\d+)\s*$")


def _l1_ds_bounds(low: int, high: int, *, max_ds: float = MAX_DS) -> tuple[float, float]:
    """Compute L1 fallback `ds` bounds where every chart can reach `low / B50_SIZE` at SSS+."""
    cap_ds = min(MAX_DS, max(1.0, max_ds))
    min_rating = max(0.0, low / float(B50_SIZE))
    min_rating_int = math.ceil(min_rating - 1e-9)
    min_achievable_ds = math.ceil((min_rating / SSSP_MULTIPLIER) * 10.0 - 1e-9) / 10.0
    ds_low = max(1.0, round(min_achievable_ds, 1))
    while ds_low < cap_ds and calc_chart_rating(ds_low, 100.5) < min_rating_int:
        ds_low = round(ds_low + 0.1, 1)

    mid_rating = (low + high) / 2.0
    ds_center = (mid_rating / float(B50_SIZE)) / 22.1
    ds_high = min(cap_ds, max(ds_low, round(ds_center + 0.5, 1)))
    return round(ds_low, 1), round(ds_high, 1)


@dataclass(frozen=True)
class PeerFreqItem:
    """Normalized high-frequency peer occurrence metadata used by both peer_b50 and recommender."""

    chart_uid: str
    pool: Literal["b15", "b35"]
    freq: float
    source_layer: Literal["L1", "L2", "L3", "hybrid"]
    sample_count: int = 0
    median_acc: float | None = None


def parse_peer_bucket(bucket: str | None, current_rating: int) -> tuple[int, int]:
    """Parse a 500-rating bucket string or auto-derive it from `current_rating`."""
    if bucket is None or not bucket.strip() or bucket.strip().lower() == "auto":
        low = max(0, (current_rating // BUCKET_SIZE) * BUCKET_SIZE)
        return low, low + BUCKET_SIZE

    raw = bucket.strip()
    match = _BUCKET_RE.match(raw)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        if high < low:
            low, high = high, low
        if high == low:
            high = low + BUCKET_SIZE
        return low, high

    if raw.isdigit():
        val = int(raw)
        low = (val // BUCKET_SIZE) * BUCKET_SIZE
        return low, low + BUCKET_SIZE

    raise ValueError(f"Invalid rating bucket format: {bucket!r}. Expected e.g. '14000-14500'.")


def format_peer_bucket(low: int, high: int) -> str:
    return f"{low}-{high}"


class PeerB50Engine:
    """Generates high-frequency B35 + B15 reference lists for any 500-rating bucket."""

    def __init__(
        self,
        store: SQLiteStore | None = None,
        peer_snapshots_dir: Path | str | None = None,
        *,
        l1_min_cnt: int = 50,
    ) -> None:
        self.store = store
        self.peer_snapshots_dir = Path(peer_snapshots_dir) if peer_snapshots_dir is not None else None
        self.l1_min_cnt = l1_min_cnt

    def _aggregate_l2(
        self,
        low: int,
        high: int,
        charts_by_uid: Mapping[str, CanonicalChart],
    ) -> tuple[dict[str, PeerFreqItem], int, tuple[int, int] | None]:
        """Aggregate L2 `peer_bests` from SQLite matching or near `[low, high)`.

        Uses narrowed nearby fallback tolerance `min(max(high - low, 100), 300)` so
        narrow queries like `15000-15200` never pull in distant `14500` peers.
        """
        if self.store is None:
            return {}, 0, None

        peers = self.store.list_peers()
        all_bests = self.store.get_peer_bests()
        if not peers or not all_bests:
            return {}, 0, None

        exact_peers = [
            p
            for p in peers
            if p.peer_id in all_bests
            and all_bests[p.peer_id]
            and p.last_rating is not None
            and low <= p.last_rating < high
        ]
        if exact_peers:
            selected_peers = exact_peers
        else:
            nearby_tol = min(max(high - low, 100), 300)
            nearby_peers = [
                p
                for p in peers
                if p.peer_id in all_bests
                and all_bests[p.peer_id]
                and (
                    p.last_rating is None
                    or (low - nearby_tol) <= p.last_rating <= (high + nearby_tol)
                )
            ]
            selected_peers = nearby_peers

        if not selected_peers:
            return {}, 0, None

        peer_count = len(selected_peers)
        ratings = [p.last_rating for p in selected_peers if p.last_rating is not None]
        rating_range = (min(ratings), max(ratings)) if ratings else None
        accs_by_uid: dict[str, list[float]] = {}
        pool_votes: dict[str, int] = {}

        for peer in selected_peers:
            seen_in_peer: set[str] = set()
            for score in all_bests.get(peer.peer_id, []):
                if score.chart_uid in seen_in_peer:
                    continue
                seen_in_peer.add(score.chart_uid)
                accs_by_uid.setdefault(score.chart_uid, []).append(score.achievement)
                chart = charts_by_uid.get(score.chart_uid)
                is_b15 = chart.is_new if chart is not None else score.is_b15
                pool_votes[score.chart_uid] = pool_votes.get(score.chart_uid, 0) + (1 if is_b15 else -1)

        items: dict[str, PeerFreqItem] = {}
        for uid, accs in accs_by_uid.items():
            chart = charts_by_uid.get(uid)
            pool: Literal["b15", "b35"] = (
                chart.pool_name if chart is not None else ("b15" if pool_votes.get(uid, 0) > 0 else "b35")
            )
            items[uid] = PeerFreqItem(
                chart_uid=uid,
                pool=pool,
                freq=round(min(1.0, len(accs) / peer_count), 4),
                source_layer="L2",
                sample_count=len(accs),
                median_acc=round(float(median(accs)), 4),
            )
        return items, peer_count, rating_range

    def _load_l3(
        self,
        low: int,
        high: int,
        charts_by_uid: Mapping[str, CanonicalChart],
    ) -> tuple[dict[str, PeerFreqItem], int]:
        """Load optional static snapshot JSON from `{peer_snapshots_dir}/{low}_{high}.json`."""
        if self.peer_snapshots_dir is None:
            return {}, 0
        snapshot_path = self.peer_snapshots_dir / f"{low}_{high}.json"
        if not snapshot_path.is_file():
            return {}, 0

        try:
            data = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}, 0

        if not isinstance(data, dict):
            return {}, 0

        sample_size = int(data.get("sample_size") or 0)
        items: dict[str, PeerFreqItem] = {}

        for key, default_pool in (("b15_freq", "b15"), ("b35_freq", "b35")):
            raw_list = data.get(key)
            if not isinstance(raw_list, list):
                continue
            for entry in raw_list:
                if not isinstance(entry, dict):
                    continue
                uid = entry.get("chart_uid")
                if not uid or not isinstance(uid, str):
                    continue
                freq = float(entry.get("freq", 0.0))
                if freq <= 0.0:
                    continue
                med_acc = entry.get("median_acc")
                chart = charts_by_uid.get(uid)
                pool: Literal["b15", "b35"] = (
                    chart.pool_name if chart is not None else default_pool  # type: ignore[assignment]
                )
                items[uid] = PeerFreqItem(
                    chart_uid=uid,
                    pool=pool,
                    freq=round(min(1.0, freq), 4),
                    source_layer="L3",
                    sample_count=int(round(sample_size * min(1.0, freq))) if sample_size > 0 else 0,
                    median_acc=round(float(med_acc), 4) if med_acc is not None else None,
                )

        return items, sample_size

    def _build_l1_fallback(
        self,
        low: int,
        high: int,
        charts_by_uid: Mapping[str, CanonicalChart],
        pool_filter: Literal["b15", "b35"],
        limit: int,
    ) -> dict[str, PeerFreqItem]:
        """Zero-config L1 fallback selecting high-popularity, high-rank charts in target `ds` range."""
        catalog_max_ds = max(
            (c.ds for c in charts_by_uid.values() if not is_utage_chart(c) and not c.is_removed),
            default=MAX_DS,
        )
        cap_ds = min(MAX_DS, max(catalog_max_ds, 1.0))
        ds_low, ds_high = _l1_ds_bounds(low, high, max_ds=cap_ds)

        want_new = pool_filter == "b15"
        pool_charts = [
            c
            for c in charts_by_uid.values()
            if c.is_new == want_new
            and not is_utage_chart(c)
            and not c.is_removed
            and ds_low <= c.ds <= ds_high
        ]
        # Prefer charts meeting minimum sample count; degrade gracefully for sparse test catalogs.
        qualified = [c for c in pool_charts if c.cnt >= self.l1_min_cnt]
        candidates = qualified if qualified else pool_charts
        if not candidates:
            return {}

        scored: list[tuple[float, CanonicalChart]] = []
        for chart in candidates:
            sssp = chart.sssp_rate if chart.sssp_rate is not None else 0.0
            sss = chart.sss_rate if chart.sss_rate is not None else 0.0
            rank_rate = 0.65 * sssp + 0.35 * sss
            if rank_rate <= 0.0:
                rank_rate = 0.05
            pop_score = math.log1p(max(chart.cnt, 1)) * rank_rate
            scored.append((pop_score, chart))

        scored.sort(key=lambda pair: (pair[0], pair[1].cnt, pair[1].sssp_rate or 0.0), reverse=True)
        top_score = scored[0][0] if scored else 1.0
        if top_score <= 0.0:
            top_score = 1.0

        items: dict[str, PeerFreqItem] = {}
        for pop_score, chart in scored[: max(limit, 1)]:
            items[chart.chart_uid] = PeerFreqItem(
                chart_uid=chart.chart_uid,
                pool=pool_filter,
                freq=round(min(1.0, pop_score / top_score), 4),
                source_layer="L1",
                sample_count=chart.cnt,
                median_acc=round(chart.global_avg, 4) if chart.global_avg is not None else None,
            )
        return items

    def _fuse_l2_l3(
        self,
        l2_items: Mapping[str, PeerFreqItem],
        l2_count: int,
        l3_items: Mapping[str, PeerFreqItem],
        l3_sample_size: int,
    ) -> dict[str, PeerFreqItem]:
        if not l2_items:
            return dict(l3_items)
        if not l3_items:
            return dict(l2_items)

        w2 = float(max(l2_count, 1))
        w3 = float(max(l3_sample_size, 1))
        fused: dict[str, PeerFreqItem] = {}
        for uid in set(l2_items) | set(l3_items):
            i2 = l2_items.get(uid)
            i3 = l3_items.get(uid)
            if i2 is not None and i3 is not None:
                freq = (w2 * i2.freq + w3 * i3.freq) / (w2 + w3)
                if i2.median_acc is not None and i3.median_acc is not None:
                    med_acc = (w2 * i2.median_acc + w3 * i3.median_acc) / (w2 + w3)
                else:
                    med_acc = i2.median_acc if i2.median_acc is not None else i3.median_acc
                fused[uid] = PeerFreqItem(
                    chart_uid=uid,
                    pool=i2.pool,
                    freq=round(min(1.0, freq), 4),
                    source_layer="hybrid",
                    sample_count=i2.sample_count + i3.sample_count,
                    median_acc=round(med_acc, 4) if med_acc is not None else None,
                )
            elif i2 is not None:
                fused[uid] = i2
            else:
                assert i3 is not None
                fused[uid] = i3
        return fused

    def get_peer_freq_map(
        self,
        rating: int,
        charts: Mapping[str, CanonicalChart] | Sequence[CanonicalChart],
        *,
        target_rating_bucket: str | None = None,
    ) -> dict[str, PeerFreqItem]:
        """Return fused L2/L3 peer frequency map for annotating tier recommendations."""
        charts_by_uid: Mapping[str, CanonicalChart] = (
            charts if isinstance(charts, Mapping) else {c.chart_uid: c for c in charts}
        )
        low, high = parse_peer_bucket(target_rating_bucket, rating)
        l2_items, l2_count, _rating_range = self._aggregate_l2(low, high, charts_by_uid)
        l3_items, l3_sample_size = self._load_l3(low, high, charts_by_uid)
        return self._fuse_l2_l3(l2_items, l2_count, l3_items, l3_sample_size)

    def get_peer_b50_reference(
        self,
        snapshot: PlayerSnapshot,
        charts: Mapping[str, CanonicalChart] | Sequence[CanonicalChart],
        *,
        target_rating_bucket: str | None = None,
        pool: Literal["all", "b15", "b35"] = "all",
        top_n: int | None = None,
    ) -> PeerB50Report:
        """Generate high-frequency B35 + B15 reference lists annotated against `snapshot`."""
        charts_by_uid: Mapping[str, CanonicalChart] = (
            charts if isinstance(charts, Mapping) else {c.chart_uid: c for c in charts}
        )
        low, high = parse_peer_bucket(target_rating_bucket, snapshot.total_rating)
        bucket_str = format_peer_bucket(low, high)

        l2_items, l2_count, l2_rating_range = self._aggregate_l2(low, high, charts_by_uid)
        l3_items, l3_sample_size = self._load_l3(low, high, charts_by_uid)
        fused = self._fuse_l2_l3(l2_items, l2_count, l3_items, l3_sample_size)

        source_layers_used: list[str] = []
        notes: list[str] = []
        if l2_items:
            source_layers_used.append("L2_peer_groups")
            if l2_rating_range is not None:
                notes.append(
                    f"已聚合 {l2_count} 位 L2 标杆玩家的 B50 数据（Rating 范围 {l2_rating_range[0]}~{l2_rating_range[1]}）。"
                )
            else:
                notes.append(f"已聚合 {l2_count} 位 L2 标杆玩家的 B50 数据。")
        if l3_items:
            source_layers_used.append("L3_snapshot")
            notes.append(f"已加载 L3 分段快照 {low}_{high}.json（样本量 {l3_sample_size}）。")

        b35_limit = top_n if top_n is not None else B35_SIZE
        b15_limit = top_n if top_n is not None else B15_SIZE

        b35_raw = [item for item in fused.values() if item.pool == "b35"]
        b15_raw = [item for item in fused.values() if item.pool == "b15"]

        used_l1_fallback = False
        if pool in ("all", "b35") and not b35_raw:
            l1_b35 = self._build_l1_fallback(low, high, charts_by_uid, "b35", b35_limit)
            if l1_b35:
                b35_raw = list(l1_b35.values())
                used_l1_fallback = True
        if pool in ("all", "b15") and not b15_raw:
            l1_b15 = self._build_l1_fallback(low, high, charts_by_uid, "b15", b15_limit)
            if l1_b15:
                b15_raw = list(l1_b15.values())
                used_l1_fallback = True

        if used_l1_fallback:
            source_layers_used.append("L1_global_fallback")
            catalog_max_ds = max(
                (c.ds for c in charts_by_uid.values() if not is_utage_chart(c) and not c.is_removed),
                default=MAX_DS,
            )
            ds_low, ds_high = _l1_ds_bounds(low, high, max_ds=min(MAX_DS, max(catalog_max_ds, 1.0)))
            notes.append(
                f"当前分段 {bucket_str} 暂无 L2/L3 标杆样本，已自动启用 L1 全网热门高评级基线兜底"
                f"（等效定数区间约 {ds_low:.1f}~{ds_high:.1f}）。"
            )

        b35_raw.sort(key=lambda x: (x.freq, x.sample_count, x.median_acc or 0.0), reverse=True)
        b15_raw.sort(key=lambda x: (x.freq, x.sample_count, x.median_acc or 0.0), reverse=True)

        score_map = {s.chart_uid: s for s in snapshot.scores}
        b50_set = set(snapshot.b35_uids) | set(snapshot.b15_uids)

        b35_entries = (
            self._annotate_entries(b35_raw[:b35_limit], charts_by_uid, score_map, b50_set, snapshot.b35_floor)
            if pool in ("all", "b35")
            else []
        )
        b15_entries = (
            self._annotate_entries(b15_raw[:b15_limit], charts_by_uid, score_map, b50_set, snapshot.b15_floor)
            if pool in ("all", "b15")
            else []
        )

        return PeerB50Report(
            account_key=snapshot.account_key,
            target_bucket=bucket_str,
            source_layers_used=source_layers_used,
            peer_group_count=l2_count,
            snapshot_sample_size=l3_sample_size,
            b35_entries=b35_entries,
            b15_entries=b15_entries,
            notes=notes,
        )

    def _annotate_entries(
        self,
        items: Sequence[PeerFreqItem],
        charts_by_uid: Mapping[str, CanonicalChart],
        score_map: Mapping[str, object],
        b50_set: set[str],
        floor_rating: int,
    ) -> list[PeerB50Entry]:
        entries: list[PeerB50Entry] = []
        for item in items:
            chart = charts_by_uid.get(item.chart_uid)
            if chart is None:
                continue
            score = score_map.get(item.chart_uid)
            user_acc: float | None = None
            user_rating: int | None = None
            in_b50 = False

            if score is not None:
                user_acc = getattr(score, "achievement", None)
                user_rating = getattr(score, "official_rating", None)
                in_b50 = bool(getattr(score, "in_b50", False) or item.chart_uid in b50_set)

            # Strictly official `chart.ds` for all Rating gains.
            gains = calc_target_gains(
                chart.ds,
                user_rating,
                floor_rating,
                current_achievement=user_acc,
                min_gain=1,
            )

            status: UserPeerStatus
            if in_b50:
                status = "in_b50"
            elif user_acc is None:
                status = "unplayed"
            elif gains:
                status = "played_patchable"
            else:
                status = "played_low"

            entries.append(
                PeerB50Entry(
                    chart_uid=chart.chart_uid,
                    title=chart.title,
                    chart_type=chart.chart_type,
                    level_index=chart.level_index,
                    pool=chart.pool_name,
                    ds=chart.ds,
                    fit_diff=chart.fit_diff,
                    freq=item.freq,
                    source_layer=item.source_layer,
                    sample_count=item.sample_count,
                    median_acc=item.median_acc,
                    sss_rate=chart.sss_rate,
                    sssp_rate=chart.sssp_rate,
                    user_status=status,
                    user_achievement=user_acc,
                    user_rating=user_rating,
                    target_gains=gains,
                )
            )
        return entries


__all__ = [
    "BUCKET_SIZE",
    "PeerB50Engine",
    "PeerFreqItem",
    "format_peer_bucket",
    "parse_peer_bucket",
]
