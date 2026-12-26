"""Catalog merger coordinating Diving-Fish, DXRating, and LXNS aliases into `SQLiteStore`.

Handles concurrent fetching (`asyncio.gather`), TTL/ETag cache checks (`cache_meta`),
HTTP 304 reuse, 14-bucket `dist` persistence, exact `internalId == int(df_song_id)`
tag/alias joining with normalized-title fallback, LXNS CN community aliases, soft-removal
of disappeared songs, and graceful fallback when optional sources fail.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Sequence
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from maimai_recommender_mcp.adapters.base import ChartStatsPayload, ChartTagsPayload
from maimai_recommender_mcp.adapters.diving_fish import DivingFishAdapter
from maimai_recommender_mcp.adapters.dxrating import (
    DXRatingAdapter,
    DXRatingError,
    normalize_title,
)
from maimai_recommender_mcp.adapters.lxns import LxnsAdapter, LxnsError
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.schema import CanonicalChart, ChartType

logger = logging.getLogger(__name__)

CACHE_KEY_DF_CATALOG = "diving_fish:music_data"
CACHE_KEY_DF_STATS = "diving_fish:chart_stats"
CACHE_KEY_DXRATING_TAGS = "dxrating:dxdata"
CACHE_KEY_LXNS_ALIASES = "lxns:aliases"

DEFAULT_CATALOG_TTL_SEC = 86400  # 24h
DEFAULT_STATS_TTL_SEC = 43200    # 12h
DEFAULT_TAGS_TTL_SEC = 86400     # 24h
DEFAULT_ALIASES_TTL_SEC = 86400  # 24h

SyncStatus = Literal["updated", "not_modified", "cached_fresh", "skipped", "failed_fallback"]


def _format_dxrating_warning(exc: BaseException) -> str:
    if isinstance(exc, httpx.TimeoutException):
        reason = "连接超时"
    elif isinstance(exc, httpx.HTTPStatusError):
        reason = f"返回 HTTP {exc.response.status_code}"
    elif isinstance(exc, httpx.ProxyError):
        reason = "代理连接失败"
    elif isinstance(exc, httpx.ConnectError):
        reason = "网络连接失败"
    else:
        reason = f"同步异常（{type(exc).__name__}）"
    return (
        f"DXRating {reason}，已跳过社区标签同步（不影响核心曲库、成绩与推分；已保留本地现有标签）。"
        "如需开启或修复，请在 .env 中配置 OVERSEAS_PROXY=http://127.0.0.1:7890 "
        "（或 socks5://127.0.0.1:7897），也可通过 DXRATING_DATA_URL 指定镜像地址。"
    )


def _format_source_warning(label: str, exc: BaseException) -> str:
    if isinstance(exc, httpx.TimeoutException):
        reason = "连接超时"
    elif isinstance(exc, httpx.HTTPStatusError):
        reason = f"返回 HTTP {exc.response.status_code}"
    else:
        reason = type(exc).__name__
    return f"{label} 同步失败（{reason}），已保留本地现有数据。"


class CatalogSyncResult(BaseModel):
    """Summary metrics returned after syncing and merging catalog data."""

    total_charts: int = 0
    stats_matched_charts: int = 0
    tags_matched_charts: int = 0
    aliases_matched_charts: int = 0
    skipped_utage_count: int = 0
    removed_charts_count: int = 0
    tag_match_rate: float = 0.0
    catalog_status: SyncStatus = "cached_fresh"
    stats_status: SyncStatus = "skipped"
    tags_status: SyncStatus = "skipped"
    aliases_status: SyncStatus = "skipped"
    stats_warning: str | None = None
    tags_warning: str | None = None
    aliases_warning: str | None = None


def build_source_id_index(
    charts: Sequence[CanonicalChart],
) -> dict[str, list[CanonicalChart]]:
    """Index charts by every external source ID value in `chart.source_ids`."""
    index: dict[str, list[CanonicalChart]] = {}
    seen_pairs: set[tuple[str, str]] = set()
    for chart in charts:
        for sid in chart.source_ids.values():
            if not sid:
                continue
            pair = (sid, chart.chart_uid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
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
                "dist": stat.dist,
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
        updates: dict[str, Any] = {"tags": new_tags, "aliases": new_aliases}
        if payload.image_name and payload.image_name.strip():
            new_source_ids = dict(chart.source_ids)
            new_source_ids["dxrating_image"] = payload.image_name.strip()
            updates["source_ids"] = new_source_ids
        charts[idx] = chart.model_copy(update=updates)
        matched += 1
    return matched


def _merge_lxns_aliases_into_charts(
    charts: list[CanonicalChart],
    aliases_by_song_id: dict[str, list[str]],
) -> int:
    """Merge LXNS public CN community aliases into charts matching `sid` or DX `sid + 10000`."""
    if not aliases_by_song_id:
        return 0

    dx_offset_aliases: dict[str, list[str]] = {}
    for raw_sid, names in aliases_by_song_id.items():
        try:
            numeric = int(raw_sid)
        except (TypeError, ValueError):
            continue
        if 0 <= numeric < 10000:
            dx_offset_aliases[str(numeric + 10000)] = names

    matched = 0
    for idx, chart in enumerate(charts):
        extra: list[str] = []
        lxns_id = chart.source_ids.get("lxns")
        if lxns_id and lxns_id in aliases_by_song_id:
            extra.extend(aliases_by_song_id[lxns_id])
        df_id = chart.source_ids.get("diving_fish")
        if df_id:
            if df_id in aliases_by_song_id:
                extra.extend(aliases_by_song_id[df_id])
            if chart.chart_type == "dx" and df_id in dx_offset_aliases:
                extra.extend(dx_offset_aliases[df_id])
        if not extra:
            continue
        merged = _dedupe_merge(chart.aliases, extra)
        if merged != chart.aliases:
            charts[idx] = chart.model_copy(update={"aliases": merged})
        matched += 1
    return matched


class CatalogMerger:
    """Coordinates Diving-Fish + DXRating + LXNS alias sync into SQLite."""

    def __init__(
        self,
        store: SQLiteStore,
        diving_fish: DivingFishAdapter,
        dxrating: DXRatingAdapter | None = None,
        *,
        lxns: LxnsAdapter | None = None,
        enable_lxns_aliases: bool = True,
        catalog_ttl_sec: int = DEFAULT_CATALOG_TTL_SEC,
        stats_ttl_sec: int = DEFAULT_STATS_TTL_SEC,
        tags_ttl_sec: int = DEFAULT_TAGS_TTL_SEC,
        aliases_ttl_sec: int = DEFAULT_ALIASES_TTL_SEC,
    ) -> None:
        self.store = store
        self.diving_fish = diving_fish
        self.dxrating = dxrating
        self.lxns = lxns
        self.enable_lxns_aliases = enable_lxns_aliases
        self.catalog_ttl_sec = catalog_ttl_sec
        self.stats_ttl_sec = stats_ttl_sec
        self.tags_ttl_sec = tags_ttl_sec
        self.aliases_ttl_sec = aliases_ttl_sec

    async def sync(self, *, force_refresh: bool = False) -> CatalogSyncResult:
        """Concurrently sync catalog, stats, DXRating tags, and optional LXNS CN aliases."""
        existing_charts = self.store.get_charts()
        existing_by_uid = {c.chart_uid: c for c in existing_charts}
        has_existing = len(existing_charts) > 0

        catalog_meta = self.store.get_cache_meta(CACHE_KEY_DF_CATALOG)
        stats_meta = self.store.get_cache_meta(CACHE_KEY_DF_STATS)
        tags_meta = self.store.get_cache_meta(CACHE_KEY_DXRATING_TAGS)
        aliases_meta = self.store.get_cache_meta(CACHE_KEY_LXNS_ALIASES)

        need_catalog = force_refresh or not has_existing or not self.store.is_cache_fresh(CACHE_KEY_DF_CATALOG)
        need_stats = force_refresh or not has_existing or not self.store.is_cache_fresh(CACHE_KEY_DF_STATS)
        need_tags = self.dxrating is not None and (
            force_refresh or not has_existing or not self.store.is_cache_fresh(CACHE_KEY_DXRATING_TAGS)
        )
        need_aliases = self.lxns is not None and self.enable_lxns_aliases and (
            force_refresh or not has_existing or not self.store.is_cache_fresh(CACHE_KEY_LXNS_ALIASES)
        )

        # Schedule all stale upstream fetches concurrently (R-08).
        task_keys: list[str] = []
        coros: list[Coroutine[Any, Any, Any]] = []

        if need_catalog:
            etag = None if force_refresh else (catalog_meta.etag if catalog_meta else None)
            task_keys.append("catalog")
            coros.append(self.diving_fish.fetch_catalog(etag=etag))
        if need_stats:
            etag = None if force_refresh else (stats_meta.etag if stats_meta else None)
            task_keys.append("stats")
            coros.append(self.diving_fish.fetch_stats(etag=etag))
        if need_tags and self.dxrating is not None:
            etag = None if force_refresh else (tags_meta.etag if tags_meta else None)
            task_keys.append("tags")
            coros.append(self.dxrating.fetch_tags(etag=etag))
        if need_aliases and self.lxns is not None:
            etag = None if force_refresh else (aliases_meta.etag if aliases_meta else None)
            task_keys.append("aliases")
            coros.append(self.lxns.fetch_aliases(etag=etag))

        outcomes: dict[str, Any] = {}
        if coros:
            results = await asyncio.gather(*coros, return_exceptions=True)
            for key, outcome in zip(task_keys, results, strict=True):
                outcomes[key] = outcome

        dirty = False
        skipped_utage = 0
        removed_charts_count = 0

        # 1. Catalog (fatal if failed)
        if not need_catalog:
            catalog_status: SyncStatus = "cached_fresh"
            charts = list(existing_charts)
        else:
            cat_outcome = outcomes["catalog"]
            if isinstance(cat_outcome, BaseException):
                raise cat_outcome
            if cat_outcome is None and has_existing:
                catalog_status = "not_modified"
                charts = list(existing_charts)
                self.store.set_cache_meta(
                    CACHE_KEY_DF_CATALOG,
                    etag=catalog_meta.etag if catalog_meta else None,
                    ttl_sec=self.catalog_ttl_sec,
                )
            elif cat_outcome is None:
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
                fresh_charts, new_etag = cat_outcome
                skipped_utage = self.diving_fish.last_skipped_utage_count
                # Preserve previously synced stats/dist/tags/aliases in case those sources hit 304/fresh/fallback.
                charts = []
                for chart in fresh_charts:
                    prev = existing_by_uid.get(chart.chart_uid)
                    if prev is not None:
                        merged_source_ids = dict(chart.source_ids)
                        prev_dx_image = prev.source_ids.get("dxrating_image")
                        if prev_dx_image and "dxrating_image" not in merged_source_ids:
                            merged_source_ids["dxrating_image"] = prev_dx_image
                        chart = chart.model_copy(
                            update={
                                "fit_diff": prev.fit_diff,
                                "global_avg": prev.global_avg,
                                "std_dev": prev.std_dev,
                                "cnt": prev.cnt,
                                "sss_rate": prev.sss_rate,
                                "sssp_rate": prev.sssp_rate,
                                "dist": prev.dist,
                                "tags": prev.tags,
                                "aliases": _dedupe_merge(prev.aliases, chart.aliases),
                                "source_ids": merged_source_ids,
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

        # 2. Community stats + 14-bucket dist (graceful fallback if existing DB present or error)
        stats_warning: str | None = None
        if not need_stats:
            stats_status: SyncStatus = "cached_fresh"
        else:
            stats_outcome = outcomes["stats"]
            if isinstance(stats_outcome, BaseException):
                if not isinstance(stats_outcome, (httpx.HTTPError, OSError, ValueError, RuntimeError)):
                    raise stats_outcome
                stats_status = "failed_fallback"
                stats_warning = _format_source_warning("Diving-Fish 统计数据", stats_outcome)
                logger.warning("Chart stats sync failed (%s); preserving existing stats.", type(stats_outcome).__name__)
            elif stats_outcome is None:
                stats_status = "not_modified"
                self.store.set_cache_meta(
                    CACHE_KEY_DF_STATS,
                    etag=stats_meta.etag if stats_meta else None,
                    ttl_sec=self.stats_ttl_sec,
                )
            else:
                stats_payloads, new_etag = stats_outcome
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
        elif not need_tags:
            tags_status = "cached_fresh"
        else:
            tags_outcome = outcomes["tags"]
            if isinstance(tags_outcome, BaseException):
                if not isinstance(tags_outcome, (httpx.HTTPError, DXRatingError, OSError)):
                    raise tags_outcome
                tags_status = "failed_fallback"
                tags_warning = _format_dxrating_warning(tags_outcome)
                logger.warning("DXRating tag sync failed (%s); preserving existing tags.", type(tags_outcome).__name__)
            elif tags_outcome is None:
                tags_status = "not_modified"
                self.store.set_cache_meta(
                    CACHE_KEY_DXRATING_TAGS,
                    etag=tags_meta.etag if tags_meta else None,
                    ttl_sec=self.tags_ttl_sec,
                )
            else:
                tag_payloads, new_etag = tags_outcome
                _merge_tags_into_charts(charts, tag_payloads)
                tags_status = "updated"
                dirty = True
                self.store.set_cache_meta(
                    CACHE_KEY_DXRATING_TAGS,
                    etag=new_etag,
                    ttl_sec=self.tags_ttl_sec,
                )

        # 4. LXNS public CN community aliases (R-09 — resilient graceful fallback)
        aliases_warning: str | None = None
        if self.lxns is None or not self.enable_lxns_aliases:
            aliases_status: SyncStatus = "skipped"
        elif not need_aliases:
            aliases_status = "cached_fresh"
        else:
            aliases_outcome = outcomes["aliases"]
            if isinstance(aliases_outcome, BaseException):
                if not isinstance(aliases_outcome, (httpx.HTTPError, LxnsError, OSError)):
                    raise aliases_outcome
                aliases_status = "failed_fallback"
                aliases_warning = _format_source_warning("LXNS 中文别名库", aliases_outcome)
                logger.warning("LXNS alias sync failed (%s); preserving existing aliases.", type(aliases_outcome).__name__)
            elif aliases_outcome is None:
                aliases_status = "not_modified"
                self.store.set_cache_meta(
                    CACHE_KEY_LXNS_ALIASES,
                    etag=aliases_meta.etag if aliases_meta else None,
                    ttl_sec=self.aliases_ttl_sec,
                )
            else:
                aliases_map, new_etag = aliases_outcome
                _merge_lxns_aliases_into_charts(charts, aliases_map)
                aliases_status = "updated"
                dirty = True
                self.store.set_cache_meta(
                    CACHE_KEY_LXNS_ALIASES,
                    etag=new_etag,
                    ttl_sec=self.aliases_ttl_sec,
                )

        if dirty and charts:
            self.store.upsert_charts(charts)
        if catalog_status == "updated" and charts:
            removed_charts_count = self.store.mark_missing_charts_removed(
                [c.chart_uid for c in charts]
            )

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
            removed_charts_count=removed_charts_count,
            tag_match_rate=tag_match_rate,
            catalog_status=catalog_status,
            stats_status=stats_status,
            tags_status=tags_status,
            aliases_status=aliases_status,
            stats_warning=stats_warning,
            tags_warning=tags_warning,
            aliases_warning=aliases_warning,
        )


__all__ = [
    "CACHE_KEY_DF_CATALOG",
    "CACHE_KEY_DF_STATS",
    "CACHE_KEY_DXRATING_TAGS",
    "CACHE_KEY_LXNS_ALIASES",
    "CatalogMerger",
    "CatalogSyncResult",
    "DEFAULT_ALIASES_TTL_SEC",
    "DEFAULT_CATALOG_TTL_SEC",
    "DEFAULT_STATS_TTL_SEC",
    "DEFAULT_TAGS_TTL_SEC",
    "build_source_id_index",
]
