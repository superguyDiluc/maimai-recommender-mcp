"""Smart HTTP routing utilities for domestic vs overseas upstream services."""

from maimai_recommender_mcp.net.router import (
    DEFAULT_DOMESTIC_DOMAINS,
    RETRYABLE_STATUS_CODES,
    NetworkMode,
    RouteKind,
    SmartHttpRouter,
    resolve_overseas_proxy,
)

__all__ = [
    "DEFAULT_DOMESTIC_DOMAINS",
    "RETRYABLE_STATUS_CODES",
    "NetworkMode",
    "RouteKind",
    "SmartHttpRouter",
    "resolve_overseas_proxy",
]
