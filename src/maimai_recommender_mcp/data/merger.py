"""Catalog merger coordinating Diving-Fish + DXRating into `SQLiteStore`.

Handles TTL/ETag cache checks (`cache_meta`), HTTP 304 reuse, exact
`internalId == int(df_song_id)` tag/alias joining with normalized-title fallback,
and preserves previously merged stats/tags when only one source refreshes.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Literal

import httpx
from pydantic import BaseModel

from maimai_recommender_mcp.adapters.base import ChartStatsPayload, ChartTagsPayload
from maimai_recommender_mcp.adapters.diving_fish import DivingFishAdapter
from maimai_recommender_mcp.adapters.dxrating import (
    DXRatingAdapter,
    DXRatingError,
    normalize_title,
)
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.schema import CanonicalChart, ChartType

logger = logging.getLogger(__name__)

CACHE_KEY_DF_CATALOG = "diving_fish:music_data"
CACHE_KEY_DF_STATS = "diving_fish:chart_stats"
CACHE_KEY_DXRATING_TAGS = "dxrating:dxdata"

DEFAULT_CATALOG_TTL_SEC = 86400  # 24h
DEFAULT_STATS_TTL_SEC = 43200    # 12h
DEFAULT_TAGS_TTL_SEC = 86400     # 24h

SyncStatus = Literal["updated", "not_modified", "cached_fresh", "skipped", "failed_fallback"]


def _format_dxrating_warning(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        reason = "连接超时"
    elif isinstance(exc, httpx.HTTPStatusError):
        reason = f"返回 HTTP {exc.response.status_code}"
    elif isinstance(exc, httpx.ProxyError):
        reason = "代理连接失败"
    elif isinstance(exc, httpx.ConnectError):
        reason = "网络连接失败"
    else:
        detail = str(exc).strip() or type(exc).__name__
        reason = f"同步异常（{detail}）"
    return (
        f"DXRating {reason}，已跳过社区标签同步（不影响核心曲库、成绩与推分；已保留本地现有标签）。"
        "如需开启或修复，请在 .env 中配置 OVERSEAS_PROXY=http://127.0.0.1:7890 "
        "（或 socks5://127.0.0.1:7897），也可通过 DXRATING_DATA_URL 指定镜像地址。"
    )


class CatalogSyncResult(BaseModel):
    """Summary metrics returned after syncing and merging catalog data."""

    total_charts: int = 0
    stats_matched_charts: int = 0
    tags_matched_charts: int = 0
    aliases_matched_charts: int = 0
    skipped_utage_count: int = 0
    tag_match_rate: float = 0.0
    catalog_status: SyncStatus = "cached_fresh"
    stats_status: SyncStatus = "skipped"
    tags_status: SyncStatus = "skipped"
    tags_warning: str | None = None


def build_source_id_index(
    charts: Sequence[CanonicalChart],
) -> dict[str, list[CanonicalChart]]:
    """Index charts by every external source ID (`diving_fish`, `lxns`, etc.)."""
    index: dict[str, list[CanonicalChart]] = {}
    for chart in charts:
        for key in ("diving_fish", "lxns"):
            sid = chart.source_ids.get(key)
            if sid:
                index.setdefault(sid, []).append(chart)
    return index


def _dedupe_merge(base: list[str], extra: list[str]) -> list[str]:
    seen = set(base)
    merged = list(base)
    for item in extra:
        text = item.strip()
        if text and text not in seen:
            seen.add(text)
            merged.append(text)
    return merged


def _merge_stats_into_charts(
    charts: list[CanonicalChart],
    stats_payloads: Sequence[ChartStatsPayload],
) -> int:
    by_id_level: dict[tuple[str, int], ChartStatsPayload] = {
        (s.source_song_id, s.level_index): s for s in stats_payloads
    }
    matched = 0
    for idx, chart in enumerate(charts):
        df_id = chart.source_ids.get("diving_fish")
        if not df_id:
            continue
        stat = by_id_level.get((df_id, chart.level_index))
        if stat is None:
            continue
        charts[idx] = chart.model_copy(
            update={
                "fit_diff": stat.fit_diff,
                "global_avg": stat.global_avg,
                "std_dev": stat.std_dev,
                "cnt": stat.cnt,
                "sss_rate": stat.sss_rate,
                "sssp_rate": stat.sssp_rate,
            }
        )
        matched += 1
    return matched


def _merge_tags_into_charts(
    charts: list[CanonicalChart],
    tag_payloads: Sequence[ChartTagsPayload],
) -> int:
    # Primary index: exact (internalId, chart_type, level_index)
    exact_index: dict[tuple[str, ChartType, int], ChartTagsPayload] = {}
    # Secondary exact index without chart_type if omitted by a TagAdapter
    id_level_index: dict[tuple[str, int], ChartTagsPayload] = {}
    # Fallback index: (normalized_title, chart_type, level_index)
    title_index: dict[tuple[str, ChartType, int], ChartTagsPayload] = {}

    for payload in tag_payloads:
        if payload.source_song_id is not None and payload.level_index is not None:
            if payload.chart_type is not None:
                exact_index[(payload.source_song_id, payload.chart_type, payload.level_index)] = payload
            else:
                id_level_index[(payload.source_song_id, payload.level_index)] = payload
        if payload.chart_type is not None and payload.level_index is not None and payload.title:
            title_key = (normalize_title(payload.title), payload.chart_type, payload.level_index)
            title_index.setdefault(title_key, payload)

    matched = 0
    for idx, chart in enumerate(charts):
        df_id = chart.source_ids.get("diving_fish")
        payload: ChartTagsPayload | None = None
        if df_id:
            payload = exact_index.get((df_id, chart.chart_type, chart.level_index))
            if payload is None:
                payload = id_level_index.get((df_id, chart.level_index))
        if payload is None:
            payload = title_index.get((normalize_title(chart.title), chart.chart_type, chart.level_index))
        if payload is None:
            continue

        new_tags = _dedupe_merge([], payload.tags)
        new_aliases = _dedupe_merge(chart.aliases, payload.aliases)
        charts[idx] = chart.model_copy(update={"tags": new_tags, "aliases": new_aliases})
        matched += 1
    return matched


class CatalogMerger:
    """Coordinates Diving-Fish + DXRating sync and persists merged `CanonicalChart` rows."""

    def __init__(
        self,
        store: SQLiteStore,
        diving_fish: DivingFishAdapter,
        dxrating: DXRatingAdapter | None = None,
        *,
        catalog_ttl_sec: int = DEFAULT_CATALOG_TTL_SEC,
        stats_ttl_sec: int = DEFAULT_STATS_TTL_SEC,
        tags_ttl_sec: int = DEFAULT_TAGS_TTL_SEC,
    ) -> None:
        self.store = store
        self.diving_fish = diving_fish
        self.dxrating = dxrating
        self.catalog_ttl_sec = catalog_ttl_sec
        self.stats_ttl_sec = stats_ttl_sec
        self.tags_ttl_sec = tags_ttl_sec

    async def sync(self, *, force_refresh: bool = False) -> CatalogSyncResult:
        """Sync catalog, stats, and community tags with TTL/ETag caching into SQLite."""
        existing_charts = self.store.get_charts()
        existing_by_uid = {c.chart_uid: c for c in existing_charts}
        has_existing = len(existing_charts) > 0

        dirty = False
        skipped_utage = 0

        # 1. Catalog (Diving-Fish /music_data)
        catalog_meta = self.store.get_cache_meta(CACHE_KEY_DF_CATALOG)
        if not force_refresh and has_existing and self.store.is_cache_fresh(CACHE_KEY_DF_CATALOG):
            catalog_status: SyncStatus = "cached_fresh"
            charts = list(existing_charts)
        else:
            etag = None if force_refresh else (catalog_meta.etag if catalog_meta else None)
            result = await self.diving_fish.fetch_catalog(etag=etag)
            if result is None and has_existing:
                catalog_status = "not_modified"
                charts = list(existing_charts)
                self.store.set_cache_meta(
                    CACHE_KEY_DF_CATALOG,
                    etag=catalog_meta.etag if catalog_meta else None,
                    ttl_sec=self.catalog_ttl_sec,
                )
            elif result is None:
                # Server returned 304 despite empty local DB — refetch unconditionally.
                forced = await self.diving_fish.fetch_catalog(etag=None)
                assert forced is not None
                charts, new_etag = forced
                skipped_utage = self.diving_fish.last_skipped_utage_count
                catalog_status = "updated"
                dirty = True
                self.store.set_cache_meta(
                    CACHE_KEY_DF_CATALOG,
                    etag=new_etag,
                    ttl_sec=self.catalog_ttl_sec,
                )
            else:
                fresh_charts, new_etag = result
                skipped_utage = self.diving_fish.last_skipped_utage_count
                # Preserve previously synced stats/tags/aliases in case those sources hit 304/fresh.
                charts = []
                for chart in fresh_charts:
                    prev = existing_by_uid.get(chart.chart_uid)
                    if prev is not None:
                        chart = chart.model_copy(
                            update={
                                "fit_diff": prev.fit_diff,
                                "global_avg": prev.global_avg,
                                "std_dev": prev.std_dev,
                                "cnt": prev.cnt,
                                "sss_rate": prev.sss_rate,
                                "sssp_rate": prev.sssp_rate,
                                "tags": prev.tags,
                                "aliases": _dedupe_merge(prev.aliases, chart.aliases),
                            }
                        )
                    charts.append(chart)
                catalog_status = "updated"
                dirty = True
                self.store.set_cache_meta(
                    CACHE_KEY_DF_CATALOG,
                    etag=new_etag,
                    ttl_sec=self.catalog_ttl_sec,
                )

        # 2. Community stats (Diving-Fish /chart_stats)
        stats_meta = self.store.get_cache_meta(CACHE_KEY_DF_STATS)
        if not force_refresh and has_existing and self.store.is_cache_fresh(CACHE_KEY_DF_STATS):
            stats_status: SyncStatus = "cached_fresh"
        else:
            etag = None if force_refresh else (stats_meta.etag if stats_meta else None)
            stats_result = await self.diving_fish.fetch_stats(etag=etag)
            if stats_result is None:
                stats_status = "not_modified"
                self.store.set_cache_meta(
                    CACHE_KEY_DF_STATS,
                    etag=stats_meta.etag if stats_meta else None,
                    ttl_sec=self.stats_ttl_sec,
                )
            else:
                stats_payloads, new_etag = stats_result
                _merge_stats_into_charts(charts, stats_payloads)
                stats_status = "updated"
                dirty = True
                self.store.set_cache_meta(
                    CACHE_KEY_DF_STATS,
                    etag=new_etag,
                    ttl_sec=self.stats_ttl_sec,
                )

        # 3. Community style tags & aliases (DXRating dxdata — resilient graceful fallback)
        tags_warning: str | None = None
        if self.dxrating is None:
            tags_status: SyncStatus = "skipped"
        else:
            tags_meta = self.store.get_cache_meta(CACHE_KEY_DXRATING_TAGS)
            if not force_refresh and has_existing and self.store.is_cache_fresh(CACHE_KEY_DXRATING_TAGS):
                tags_status = "cached_fresh"
            else:
                etag = None if force_refresh else (tags_meta.etag if tags_meta else None)
                try:
                    tags_result = await self.dxrating.fetch_tags(etag=etag)
                except (httpx.HTTPError, DXRatingError, OSError) as exc:
                    tags_status = "failed_fallback"
                    tags_warning = _format_dxrating_warning(exc)
                    logger.warning(
                        "DXRating tag sync failed (%s); preserving existing tags.",
                        exc,
                    )
                else:
                    if tags_result is None:
                        tags_status = "not_modified"
                        self.store.set_cache_meta(
                            CACHE_KEY_DXRATING_TAGS,
                            etag=tags_meta.etag if tags_meta else None,
                            ttl_sec=self.tags_ttl_sec,
                        )
                    else:
                        tag_payloads, new_etag = tags_result
                        _merge_tags_into_charts(charts, tag_payloads)
                        tags_status = "updated"
                        dirty = True
                        self.store.set_cache_meta(
                            CACHE_KEY_DXRATING_TAGS,
                            etag=new_etag,
                            ttl_sec=self.tags_ttl_sec,
                        )

        if dirty and charts:
            self.store.upsert_charts(charts)

        total_charts = len(charts)
        stats_matched = sum(1 for c in charts if c.cnt > 0 or c.fit_diff is not None)
        tags_matched = sum(1 for c in charts if c.tags)
        aliases_matched = sum(1 for c in charts if c.aliases)
        tag_match_rate = round(tags_matched / total_charts, 4) if total_charts > 0 else 0.0

        return CatalogSyncResult(
            total_charts=total_charts,
            stats_matched_charts=stats_matched,
            tags_matched_charts=tags_matched,
            aliases_matched_charts=aliases_matched,
            skipped_utage_count=skipped_utage,
            tag_match_rate=tag_match_rate,
            catalog_status=catalog_status,
            stats_status=stats_status,
            tags_status=tags_status,
            tags_warning=tags_warning,
        )


__all__ = [
    "CACHE_KEY_DF_CATALOG",
    "CACHE_KEY_DF_STATS",
    "CACHE_KEY_DXRATING_TAGS",
    "CatalogMerger",
    "CatalogSyncResult",
    "DEFAULT_CATALOG_TTL_SEC",
    "DEFAULT_STATS_TTL_SEC",
    "DEFAULT_TAGS_TTL_SEC",
    "build_source_id_index",
]
