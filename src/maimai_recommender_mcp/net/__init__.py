"""Smart HTTP routing utilities for domestic vs overseas upstream services."""

from maimai_recommender_mcp.net.router import (
    DEFAULT_DOMESTIC_DOMAINS,
    FALLBACK_EXCEPTIONS,
    RETRYABLE_STATUS_CODES,
    NetworkMode,
    RouteKind,
    SmartHttpRouter,
    build_ssl_context,
    resolve_overseas_proxy,
    sanitize_error_message,
)

__all__ = [
    "DEFAULT_DOMESTIC_DOMAINS",
    "FALLBACK_EXCEPTIONS",
    "RETRYABLE_STATUS_CODES",
    "NetworkMode",
    "RouteKind",
    "SmartHttpRouter",
    "build_ssl_context",
    "resolve_overseas_proxy",
    "sanitize_error_message",
]
