"""Abstract base contracts for external data channel adapters.

Every external source (Diving-Fish, LXNS, DXRating, Arcade QR, future channels)
implements one or more of these ABCs to convert platform-specific payloads into
the internal Canonical Schema.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from maimai_recommender_mcp.schema import CanonicalChart, ChartType, PlayerSnapshot


class ChartStatsPayload(BaseModel):
    """Normalized per-chart community statistics payload produced by a `StatsAdapter`."""

    source: str
    source_song_id: str
    chart_type: ChartType | None = None
    level_index: int = Field(ge=0, le=4)
    fit_diff: float | None = None
    global_avg: float | None = None
    std_dev: float | None = None
    cnt: int = Field(default=0, ge=0)
    sss_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    sssp_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    dist: list[float] | None = None


class ChartTagsPayload(BaseModel):
    """Normalized community tag & alias payload produced by a `TagAdapter`."""

    source: str
    title: str
    chart_type: ChartType | None = None
    level_index: int | None = Field(default=None, ge=0, le=4)
    source_song_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    image_name: str | None = None


class CatalogAdapter(ABC):
    """Supplies canonical song/chart catalog metadata (`ds`, `bpm`, `notes`, `is_new`)."""

    name: str

    @abstractmethod
    async def fetch_catalog(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[CanonicalChart], str | None] | None:
        """Fetch chart catalog.

        Returns:
            `(charts, new_etag)` when updated, or `None` if remote returned HTTP 304.
        """


class StatsAdapter(ABC):
    """Supplies community chart statistics (`fit_diff`, `avg`, `std_dev`, `cnt`, SSS/SSS+)."""

    name: str

    @abstractmethod
    async def fetch_stats(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[ChartStatsPayload], str | None] | None:
        """Fetch community statistics.

        Returns:
            `(stats, new_etag)` when updated, or `None` if remote returned HTTP 304.
        """


class TagAdapter(ABC):
    """Supplies community chart style tags and song aliases (e.g. DXRating `dxdata`)."""

    name: str

    @abstractmethod
    async def fetch_tags(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[ChartTagsPayload], str | None] | None:
        """Fetch community chart tags/aliases.

        Returns:
            `(tag_payloads, new_etag)` when updated, or `None` if remote returned HTTP 304.
        """


class ScoreAdapter(ABC):
    """Supplies player score snapshots (B50 and/or full records)."""

    name: str

    @abstractmethod
    async def fetch_player_snapshot(
        self,
        account: str | None = None,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch a player's latest scores and convert them into a `PlayerSnapshot`."""

    async def fetch_peer_bests(
        self,
        account: str,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch a public benchmark player's B50 snapshot.

        Defaults to `fetch_player_snapshot`; adapters that offer a lighter
        public-B50-only endpoint can override this.
        """
        return await self.fetch_player_snapshot(
            account,
            charts_by_source_id=charts_by_source_id,
            **kwargs,
        )


class AdapterRegistry:
    """Central registry mapping adapter names to concrete adapter instances."""

    def __init__(self) -> None:
        self._catalogs: dict[str, CatalogAdapter] = {}
        self._stats: dict[str, StatsAdapter] = {}
        self._tags: dict[str, TagAdapter] = {}
        self._scores: dict[str, ScoreAdapter] = {}

    def register_catalog(self, adapter: CatalogAdapter) -> None:
        self._catalogs[adapter.name] = adapter

    def register_stats(self, adapter: StatsAdapter) -> None:
        self._stats[adapter.name] = adapter

    def register_tag(self, adapter: TagAdapter) -> None:
        self._tags[adapter.name] = adapter

    def register_score(self, adapter: ScoreAdapter) -> None:
        self._scores[adapter.name] = adapter

    def get_catalog(self, name: str) -> CatalogAdapter:
        if name not in self._catalogs:
            raise KeyError(f"Unknown catalog adapter: {name!r}")
        return self._catalogs[name]

    def get_stats(self, name: str) -> StatsAdapter:
        if name not in self._stats:
            raise KeyError(f"Unknown stats adapter: {name!r}")
        return self._stats[name]

    def get_tag(self, name: str) -> TagAdapter:
        if name not in self._tags:
            raise KeyError(f"Unknown tag adapter: {name!r}")
        return self._tags[name]

    def get_score(self, name: str) -> ScoreAdapter:
        if name not in self._scores:
            raise KeyError(f"Unknown score adapter: {name!r}")
        return self._scores[name]

    def list_catalogs(self) -> list[str]:
        return list(self._catalogs.keys())

    def list_stats(self) -> list[str]:
        return list(self._stats.keys())

    def list_tags(self) -> list[str]:
        return list(self._tags.keys())

    def list_scores(self) -> list[str]:
        return list(self._scores.keys())


__all__ = [
    "AdapterRegistry",
    "CatalogAdapter",
    "ChartStatsPayload",
    "ChartTagsPayload",
    "ScoreAdapter",
    "StatsAdapter",
    "TagAdapter",
]
