"""External channel adapter interfaces and registry."""

from maimai_recommender_mcp.adapters.base import (
    AdapterRegistry,
    CatalogAdapter,
    ChartStatsPayload,
    ChartTagsPayload,
    ScoreAdapter,
    StatsAdapter,
    TagAdapter,
)

__all__ = [
    "AdapterRegistry",
    "CatalogAdapter",
    "ChartStatsPayload",
    "ChartTagsPayload",
    "ScoreAdapter",
    "StatsAdapter",
    "TagAdapter",
]
