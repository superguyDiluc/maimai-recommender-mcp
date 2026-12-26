"""Dual-pool HTTP router splitting domestic direct traffic from overseas proxy traffic."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import ssl
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit, urlunsplit

import certifi
import httpx

if TYPE_CHECKING:
    from maimai_recommender_mcp.config import Settings

logger = logging.getLogger(__name__)

NetworkMode = Literal["auto", "direct", "proxy_all"]
RouteKind = Literal["domestic", "overseas"]

DEFAULT_DOMESTIC_DOMAINS: tuple[str, ...] = (
    "diving-fish.com",
    "maimai.lxns.net",
)

PROXY_ENV_VARS: tuple[str, ...] = (
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
)

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 502, 503, 504})

FALLBACK_EXCEPTIONS: tuple[type[BaseException], ...] = (
    httpx.ProxyError,
    httpx.ConnectError,
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
    ssl.SSLError,
)

CA_BUNDLE_ENV_VARS: tuple[str, ...] = (
    "CUSTOM_CA_BUNDLE",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
)


def build_ssl_context(
    custom_ca_bundle: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> ssl.SSLContext:
    """Build a unified SSLContext combining OS CA store, `certifi`, and custom CA bundles.

    Because `httpx.AsyncClient(trust_env=False)` disables reading `SSL_CERT_FILE` /
    `SSL_CERT_DIR` automatically, this helper explicitly merges:
    1. OS default trust store via `ssl.create_default_context(ssl.Purpose.SERVER_AUTH)`
       (also honors process `SSL_CERT_FILE` / `SSL_CERT_DIR`).
    2. `certifi.where()` so stripped containers without `/etc/ssl/certs` still verify public CAs.
    3. Optional `custom_ca_bundle` and env vars `CUSTOM_CA_BUNDLE`, `SSL_CERT_FILE`,
       `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE` (file via `cafile=` or directory via `capath=`).
    """
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    loaded: set[str] = set()

    def _load_candidate(source_name: str, raw_path: str | None) -> None:
        if not raw_path or not raw_path.strip():
            return
        expanded = os.path.expanduser(raw_path.strip())
        path = Path(expanded)
        resolved = str(path.resolve(strict=False))
        if resolved in loaded:
            return
        try:
            if path.is_file():
                ctx.load_verify_locations(cafile=str(path))
                loaded.add(resolved)
            elif path.is_dir():
                ctx.load_verify_locations(capath=str(path))
                loaded.add(resolved)
            else:
                logger.warning(
                    "Ignoring invalid CA bundle path from %s: %s",
                    source_name,
                    raw_path.strip(),
                )
        except (OSError, ssl.SSLError) as exc:
            logger.warning(
                "Failed to load CA bundle from %s (%s): %s",
                source_name,
                raw_path.strip(),
                exc,
            )

    _load_candidate("certifi", certifi.where())
    _load_candidate("CUSTOM_CA_BUNDLE", custom_ca_bundle)

    env = os.environ if environ is None else environ
    for var in CA_BUNDLE_ENV_VARS:
        _load_candidate(var, env.get(var))

    return ctx


def _extract_host(url_or_host: str) -> str | None:
    raw = url_or_host.strip()
    if not raw:
        return None
    if "://" in raw:
        host = urlsplit(raw).hostname
    else:
        host = urlsplit(f"//{raw}").hostname
    return host.lower() if host else None


_URL_CRED_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^\s/?#]+@")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[^\s\"',;}]+")
_HEADER_SECRET_RE = re.compile(
    r"(?i)((?:import-token|x-user-token|authorization|api[-_]?token|auth[-_]?token)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s\"',;}]+"
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|key|api_key|access_token|secret|password|auth)=)[^&\s\"']+"
)
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_SGWCMAID_SECRET_RE = re.compile(r"\bSGWCMAID[A-Za-z0-9]{12,}\b")


def sanitize_error_message(msg: str) -> str:
    """Redact proxy credentials, auth headers, tokens, and SGWCMAID codes from text."""
    if not msg:
        return ""
    cleaned = _URL_CRED_RE.sub(r"\1***@", msg)
    cleaned = _HEADER_SECRET_RE.sub(r"\1***", cleaned)
    cleaned = _BEARER_RE.sub(r"\1***", cleaned)
    cleaned = _QUERY_SECRET_RE.sub(r"\1***", cleaned)
    cleaned = _SGWCMAID_SECRET_RE.sub("SGWCMAID***", cleaned)
    cleaned = _LONG_HEX_RE.sub("***", cleaned)
    return cleaned


def _redact_proxy_url(proxy_url: str | None) -> str:
    if not proxy_url:
        return "<none>"
    parts = urlsplit(proxy_url)
    if "@" in parts.netloc:
        hostport = parts.netloc.rsplit("@", 1)[1]
        return urlunsplit((parts.scheme, f"***@{hostport}", parts.path, parts.query, parts.fragment))
    return proxy_url


def resolve_overseas_proxy(
    overseas_proxy: str | None = None,
    *,
    network_mode: NetworkMode = "auto",
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve the effective proxy URL for overseas (or `proxy_all`) requests.

    Priority:
    1. If `network_mode == "direct"`, always return `None`.
    2. Explicit `overseas_proxy` setting when non-empty.
    3. Standard proxy env vars (`HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`).
    """
    if network_mode == "direct":
        return None
    if overseas_proxy is not None and overseas_proxy.strip():
        return overseas_proxy.strip()
    env = os.environ if environ is None else environ
    for var in PROXY_ENV_VARS:
        candidate = env.get(var)
        if candidate and candidate.strip():
            return candidate.strip()
    return None


class SmartHttpRouter:
    """Manages separate direct and proxied `httpx.AsyncClient` pools with retries & fallback.

    Routing rules:
    - `auto`:
      - `route="domestic"` -> `direct_client` (`trust_env=False`, never bypasses via global proxy),
        with symmetric 1x fallback to `overseas_client` (and short per-host TTL memory) when a
        proxy is available and direct egress fails (e.g. `SSL: WRONG_VERSION_NUMBER`, timeout,
        connect error, or remote protocol error).
      - `route="overseas"` -> `overseas_client` when a proxy is configured, with automatic
        1x fallback to `direct_client` if the proxy fails.
    - `direct`: always `direct_client`.
    - `proxy_all`: always `overseas_client` when a proxy is configured, else `direct_client`.
    """

    def __init__(
        self,
        *,
        network_mode: NetworkMode = "auto",
        overseas_proxy: str | None = None,
        custom_ca_bundle: str | None = None,
        ssl_context: ssl.SSLContext | None = None,
        domestic_fallback_ttl_sec: float = 300.0,
        timeout: float | httpx.Timeout = 30.0,
        domestic_domains: Sequence[str] | None = None,
        default_retries: int = 2,
        backoff_base_sec: float = 0.4,
        direct_client: httpx.AsyncClient | None = None,
        overseas_client: httpx.AsyncClient | None = None,
        client: httpx.AsyncClient | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.network_mode: NetworkMode = network_mode
        self.timeout = timeout
        self.default_retries = max(0, default_retries)
        self.backoff_base_sec = max(0.0, backoff_base_sec)
        self.domestic_fallback_ttl_sec = max(0.0, domestic_fallback_ttl_sec)
        self._domestic_proxy_fallback_until: dict[str, float] = {}

        domains: list[str] = list(DEFAULT_DOMESTIC_DOMAINS)
        if domestic_domains:
            for item in domestic_domains:
                host = _extract_host(item)
                if host and host not in domains:
                    domains.append(host)
        self.domestic_domains: tuple[str, ...] = tuple(domains)

        self.resolved_proxy: str | None = resolve_overseas_proxy(
            overseas_proxy,
            network_mode=network_mode,
            environ=environ,
        )
        self.ssl_context: ssl.SSLContext = (
            ssl_context
            if ssl_context is not None
            else build_ssl_context(custom_ca_bundle, environ=environ)
        )

        # Injected clients are caller-owned and never closed by aclose().
        self._direct_client: httpx.AsyncClient | None = direct_client if direct_client is not None else client
        self._owns_direct: bool = False
        self._overseas_client: httpx.AsyncClient | None = (
            overseas_client if overseas_client is not None else client
        )
        self._owns_overseas: bool = False
        self._has_injected_overseas: bool = overseas_client is not None or client is not None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        timeout: float | httpx.Timeout = 30.0,
        default_retries: int = 2,
        backoff_base_sec: float = 0.4,
    ) -> SmartHttpRouter:
        """Build a router configured from application `Settings`."""
        return cls(
            network_mode=settings.network_mode,
            overseas_proxy=settings.overseas_proxy,
            custom_ca_bundle=settings.custom_ca_bundle,
            timeout=timeout,
            domestic_domains=(settings.diving_fish_base_url, settings.lxns_base_url),
            default_retries=default_retries,
            backoff_base_sec=backoff_base_sec,
        )

    @property
    def has_overseas_proxy(self) -> bool:
        """Return True if an overseas proxy URL or injected overseas client is active."""
        return self.network_mode != "direct" and (
            self.resolved_proxy is not None or self._has_injected_overseas
        )

    def _is_domestic_fallback_cached(self, host: str | None) -> bool:
        if not host or self.domestic_fallback_ttl_sec <= 0:
            return False
        expires_at = self._domestic_proxy_fallback_until.get(host)
        if expires_at is None:
            return False
        if time.monotonic() >= expires_at:
            self._domestic_proxy_fallback_until.pop(host, None)
            return False
        return True

    def _record_domestic_fallback(self, host: str | None) -> None:
        if host and self.domestic_fallback_ttl_sec > 0:
            self._domestic_proxy_fallback_until[host] = (
                time.monotonic() + self.domestic_fallback_ttl_sec
            )

    def classify_url(self, url: str) -> RouteKind:
        """Classify a URL as `domestic` or `overseas` based on configured domain suffixes."""
        host = _extract_host(url)
        if not host:
            return "overseas"
        for domain in self.domestic_domains:
            if host == domain or host.endswith(f".{domain}"):
                return "domestic"
        return "overseas"

    def _get_direct_client(self) -> httpx.AsyncClient:
        if self._direct_client is None:
            self._direct_client = httpx.AsyncClient(
                verify=self.ssl_context,
                trust_env=False,
                timeout=self.timeout,
            )
            self._owns_direct = True
        return self._direct_client

    def _get_overseas_client(self) -> httpx.AsyncClient:
        if self._overseas_client is not None:
            return self._overseas_client
        if self.resolved_proxy is None:
            return self._get_direct_client()
        self._overseas_client = httpx.AsyncClient(
            proxy=self.resolved_proxy,
            verify=self.ssl_context,
            trust_env=False,
            timeout=self.timeout,
        )
        self._owns_overseas = True
        return self._overseas_client

    def _select_client(
        self,
        route: RouteKind,
        *,
        host: str | None = None,
    ) -> tuple[httpx.AsyncClient, bool]:
        """Return `(client, is_overseas_proxy_client)` for the given route and mode."""
        if self.network_mode == "direct":
            return self._get_direct_client(), False
        if self.network_mode == "proxy_all":
            if self.has_overseas_proxy:
                return self._get_overseas_client(), True
            return self._get_direct_client(), False
        # network_mode == "auto"
        if route == "overseas" and self.has_overseas_proxy:
            return self._get_overseas_client(), True
        if (
            route == "domestic"
            and self.has_overseas_proxy
            and self._is_domestic_fallback_cached(host)
        ):
            return self._get_overseas_client(), True
        return self._get_direct_client(), False

    async def _send_with_retries(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        json_body: Any,
        params: Mapping[str, Any] | None,
        retries: int,
        fail_fast_on_proxy_error: bool,
    ) -> httpx.Response:
        attempt = 0
        while True:
            try:
                response = await client.request(
                    method,
                    url,
                    headers=headers,
                    json=json_body,
                    params=params,
                )
            except ssl.SSLError:
                raise
            except (httpx.ProxyError, httpx.ConnectError, httpx.RemoteProtocolError):
                if fail_fast_on_proxy_error or attempt >= retries:
                    raise
                delay = self.backoff_base_sec * (2**attempt)
                attempt += 1
                if delay > 0:
                    await asyncio.sleep(delay)
                continue
            except httpx.TimeoutException:
                if fail_fast_on_proxy_error or attempt >= retries:
                    raise
                delay = self.backoff_base_sec * (2**attempt)
                attempt += 1
                if delay > 0:
                    await asyncio.sleep(delay)
                continue

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < retries:
                await response.aclose()
                delay = self.backoff_base_sec * (2**attempt)
                attempt += 1
                if delay > 0:
                    await asyncio.sleep(delay)
                continue

            return response

    async def request(
        self,
        method: str,
        url: str,
        *,
        route: RouteKind = "domestic",
        headers: dict[str, str] | None = None,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        retries: int | None = None,
    ) -> httpx.Response:
        """Send an HTTP request using the configured routing mode, retry policy, and fallback."""
        effective_retries = self.default_retries if retries is None else max(0, retries)
        host = _extract_host(url)
        client, using_proxy = self._select_client(route, host=host)
        used_cached_domestic_proxy = (
            self.network_mode == "auto" and route == "domestic" and using_proxy
        )
        allow_direct_fallback = (
            self.network_mode == "auto" and route == "overseas" and using_proxy
        )
        allow_proxy_fallback = (
            self.network_mode == "auto"
            and route == "domestic"
            and not using_proxy
            and self.has_overseas_proxy
        )
        fail_fast = allow_direct_fallback or allow_proxy_fallback

        try:
            return await self._send_with_retries(
                client,
                method,
                url,
                headers=headers,
                json_body=json,
                params=params,
                retries=effective_retries,
                fail_fast_on_proxy_error=fail_fast,
            )
        except FALLBACK_EXCEPTIONS as exc:
            if allow_proxy_fallback:
                logger.warning(
                    "Domestic direct request failed for %s (%s); falling back to proxy %s once.",
                    url,
                    type(exc).__name__,
                    _redact_proxy_url(self.resolved_proxy),
                )
                overseas_client = self._get_overseas_client()
                response = await overseas_client.request(
                    method,
                    url,
                    headers=headers,
                    json=json,
                    params=params,
                )
                self._record_domestic_fallback(host)
                return response
            if allow_direct_fallback:
                logger.warning(
                    "Overseas proxy %s failed for %s (%s); falling back to direct connection once.",
                    _redact_proxy_url(self.resolved_proxy),
                    url,
                    type(exc).__name__,
                )
                direct_client = self._get_direct_client()
                return await direct_client.request(
                    method,
                    url,
                    headers=headers,
                    json=json,
                    params=params,
                )
            if used_cached_domestic_proxy and host:
                self._domestic_proxy_fallback_until.pop(host, None)
            raise

    async def aclose(self) -> None:
        """Close any `httpx.AsyncClient` instances owned by this router."""
        if self._owns_direct and self._direct_client is not None:
            await self._direct_client.aclose()
            self._direct_client = None
            self._owns_direct = False
        if self._owns_overseas and self._overseas_client is not None:
            await self._overseas_client.aclose()
            self._overseas_client = None
            self._owns_overseas = False

    async def __aenter__(self) -> SmartHttpRouter:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()


__all__ = [
    "CA_BUNDLE_ENV_VARS",
    "DEFAULT_DOMESTIC_DOMAINS",
    "FALLBACK_EXCEPTIONS",
    "PROXY_ENV_VARS",
    "RETRYABLE_STATUS_CODES",
    "NetworkMode",
    "RouteKind",
    "SmartHttpRouter",
    "build_ssl_context",
    "resolve_overseas_proxy",
    "sanitize_error_message",
]
