"""Unit tests for SmartHttpRouter, Settings network fields, and adapter routing."""

from __future__ import annotations

import logging
import ssl
from pathlib import Path
from typing import Any

import certifi
import httpx
import pytest
import respx

from maimai_recommender_mcp.adapters.diving_fish import (
    DEFAULT_BASE_URL as DF_BASE_URL,
    DivingFishAdapter,
)
from maimai_recommender_mcp.adapters.dxrating import (
    DEFAULT_DXDATA_URL,
    DXRatingAdapter,
)
from maimai_recommender_mcp.adapters.lxns import (
    DEFAULT_LXNS_BASE_URL,
    LxnsAdapter,
)
from maimai_recommender_mcp.config import (
    DEFAULT_DIVING_FISH_BASE_URL,
    DEFAULT_DXRATING_DATA_URL,
    DEFAULT_LXNS_BASE_URL,
    Settings,
)
from maimai_recommender_mcp.net.router import (
    SmartHttpRouter,
    build_ssl_context,
    resolve_overseas_proxy,
)


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# Settings tests
# ---------------------------------------------------------------------------


def test_settings_network_defaults_and_empty_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "NETWORK_MODE",
        "OVERSEAS_PROXY",
        "DIVING_FISH_BASE_URL",
        "LXNS_BASE_URL",
        "DXRATING_DATA_URL",
        "CATALOG_TTL_SEC",
        "STATS_TTL_SEC",
        "TAGS_TTL_SEC",
    ):
        monkeypatch.delenv(var, raising=False)

    s = Settings(_env_file=None)
    assert s.network_mode == "auto"
    assert s.overseas_proxy is None
    assert s.diving_fish_base_url == DEFAULT_DIVING_FISH_BASE_URL
    assert s.lxns_base_url == DEFAULT_LXNS_BASE_URL
    assert s.dxrating_data_url == DEFAULT_DXRATING_DATA_URL
    assert s.catalog_ttl_sec == 86400
    assert s.stats_ttl_sec == 43200
    assert s.tags_ttl_sec == 86400

    # Empty strings fall back cleanly to None / official defaults
    s_blank = Settings(
        _env_file=None,
        network_mode="",  # type: ignore[arg-type]
        overseas_proxy="   ",
        diving_fish_base_url="  ",
        lxns_base_url="",
        dxrating_data_url="",
        catalog_ttl_sec="",  # type: ignore[arg-type]
        stats_ttl_sec=" ",  # type: ignore[arg-type]
        tags_ttl_sec="",  # type: ignore[arg-type]
    )
    assert s_blank.network_mode == "auto"
    assert s_blank.overseas_proxy is None
    assert s_blank.diving_fish_base_url == DEFAULT_DIVING_FISH_BASE_URL
    assert s_blank.lxns_base_url == DEFAULT_LXNS_BASE_URL
    assert s_blank.dxrating_data_url == DEFAULT_DXRATING_DATA_URL
    assert s_blank.catalog_ttl_sec == 86400
    assert s_blank.stats_ttl_sec == 43200
    assert s_blank.tags_ttl_sec == 86400

    s_custom = Settings(
        _env_file=None,
        network_mode="PROXY_ALL",  # type: ignore[arg-type]
        overseas_proxy="  socks5://127.0.0.1:7897  ",
        diving_fish_base_url="https://mirror.example.cn/df/",
        lxns_base_url="https://mirror.example.cn/lxns/",
        dxrating_data_url="https://mirror.example.org/dxdata",
        catalog_ttl_sec=3600,
        stats_ttl_sec=1800,
        tags_ttl_sec=7200,
    )
    assert s_custom.network_mode == "proxy_all"
    assert s_custom.overseas_proxy == "socks5://127.0.0.1:7897"
    assert s_custom.diving_fish_base_url == "https://mirror.example.cn/df"
    assert s_custom.lxns_base_url == "https://mirror.example.cn/lxns"
    assert s_custom.dxrating_data_url == "https://mirror.example.org/dxdata"
    assert (s_custom.catalog_ttl_sec, s_custom.stats_ttl_sec, s_custom.tags_ttl_sec) == (
        3600,
        1800,
        7200,
    )


# ---------------------------------------------------------------------------
# Proxy resolution & classification tests
# ---------------------------------------------------------------------------


def test_resolve_overseas_proxy_precedence() -> None:
    env = {
        "HTTPS_PROXY": "http://env-https:7890",
        "HTTP_PROXY": "http://env-http:7890",
        "ALL_PROXY": "socks5://env-all:7897",
    }
    assert resolve_overseas_proxy("http://explicit:8080", network_mode="auto", environ=env) == (
        "http://explicit:8080"
    )
    assert resolve_overseas_proxy(None, network_mode="auto", environ=env) == "http://env-https:7890"
    assert resolve_overseas_proxy("", network_mode="auto", environ={"ALL_PROXY": "socks5://127.0.0.1:7897"}) == (
        "socks5://127.0.0.1:7897"
    )
    assert resolve_overseas_proxy("http://explicit:8080", network_mode="direct", environ=env) is None
    assert resolve_overseas_proxy(None, network_mode="auto", environ={"HTTPS_PROXY": "   "}) is None


def test_classify_url_and_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        network_mode="auto",
        overseas_proxy="socks5://127.0.0.1:7897",
        diving_fish_base_url="https://df-mirror.example.cn/api",
        lxns_base_url="https://lxns-mirror.example.cn/api",
    )
    router = SmartHttpRouter.from_settings(settings)
    assert router.classify_url("https://www.diving-fish.com/api/maimaidxprober/music_data") == "domestic"
    assert router.classify_url("https://maimai.lxns.net/api/v0/maimai/song/list") == "domestic"
    assert router.classify_url("https://df-mirror.example.cn/api/music_data") == "domestic"
    assert router.classify_url("https://lxns-mirror.example.cn/api/player/1/bests") == "domestic"
    assert router.classify_url("https://miruku.dxrating.net/api/v1/dxdata") == "overseas"
    assert router.resolved_proxy == "socks5://127.0.0.1:7897"


# ---------------------------------------------------------------------------
# Routing mode tests
# ---------------------------------------------------------------------------


async def test_auto_mode_splits_domestic_direct_and_overseas_proxy() -> None:
    direct_hits: list[str] = []
    proxy_hits: list[str] = []

    def direct_handler(request: httpx.Request) -> httpx.Response:
        direct_hits.append(str(request.url))
        return httpx.Response(200, json={"via": "direct"})

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        proxy_hits.append(str(request.url))
        return httpx.Response(200, json={"via": "proxy"})

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        async with SmartHttpRouter(
            network_mode="auto",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        ) as router:
            r_dom = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic")
            r_ov = await router.request("GET", DEFAULT_DXDATA_URL, route="overseas")

        assert r_dom.json() == {"via": "direct"}
        assert r_ov.json() == {"via": "proxy"}
        assert direct_hits == [f"{DF_BASE_URL}/music_data"]
        assert proxy_hits == [DEFAULT_DXDATA_URL]
        # Injected clients must NOT be closed by router.aclose()
        assert not d_client.is_closed
        assert not p_client.is_closed


async def test_auto_mode_without_proxy_uses_direct_for_overseas() -> None:
    direct_hits: list[str] = []

    def direct_handler(request: httpx.Request) -> httpx.Response:
        direct_hits.append(str(request.url))
        return httpx.Response(200, json={"via": "direct"})

    async with _mock_client(direct_handler) as d_client:
        router = SmartHttpRouter(
            network_mode="auto",
            overseas_proxy=None,
            direct_client=d_client,
            environ={},
        )
        resp = await router.request("GET", DEFAULT_DXDATA_URL, route="overseas")
        assert resp.json() == {"via": "direct"}
        assert direct_hits == [DEFAULT_DXDATA_URL]
        await router.aclose()


async def test_direct_and_proxy_all_modes() -> None:
    direct_hits: list[str] = []
    proxy_hits: list[str] = []

    def direct_handler(request: httpx.Request) -> httpx.Response:
        direct_hits.append(str(request.url))
        return httpx.Response(200, json={"via": "direct"})

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        proxy_hits.append(str(request.url))
        return httpx.Response(200, json={"via": "proxy"})

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        direct_router = SmartHttpRouter(
            network_mode="direct",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            environ={"HTTPS_PROXY": "http://127.0.0.1:7890"},
        )
        assert direct_router.resolved_proxy is None
        await direct_router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic")
        await direct_router.request("GET", DEFAULT_DXDATA_URL, route="overseas")
        assert len(direct_hits) == 2
        assert len(proxy_hits) == 0

        direct_hits.clear()
        proxy_router = SmartHttpRouter(
            network_mode="proxy_all",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
        )
        await proxy_router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic")
        await proxy_router.request("GET", DEFAULT_DXDATA_URL, route="overseas")
        assert len(direct_hits) == 0
        assert len(proxy_hits) == 2


async def test_proxy_all_without_proxy_falls_back_to_direct() -> None:
    hits: list[str] = []

    async with _mock_client(
        lambda req: (hits.append(str(req.url)), httpx.Response(200, text="ok"))[1]
    ) as d_client:
        router = SmartHttpRouter(
            network_mode="proxy_all",
            overseas_proxy=None,
            direct_client=d_client,
            environ={},
        )
        resp = await router.request("GET", DEFAULT_DXDATA_URL, route="overseas")
        assert resp.status_code == 200
        assert hits == [DEFAULT_DXDATA_URL]


# ---------------------------------------------------------------------------
# Proxy failure fallback & credential redaction tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_cls",
    [httpx.ProxyError, httpx.ConnectError],
)
async def test_auto_mode_overseas_proxy_error_falls_back_once_to_direct(
    exc_cls: type[httpx.TransportError],
    caplog: pytest.LogCaptureFixture,
) -> None:
    proxy_calls = 0
    direct_calls = 0

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        raise exc_cls("proxy unreachable", request=request)

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        return httpx.Response(200, json={"fallback": True})

    with caplog.at_level(logging.WARNING, logger="maimai_recommender_mcp.net.router"):
        async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
            router = SmartHttpRouter(
                network_mode="auto",
                overseas_proxy="http://alice:s3cr3t@127.0.0.1:7890",
                direct_client=d_client,
                overseas_client=p_client,
                backoff_base_sec=0.0,
            )
            resp = await router.request("GET", DEFAULT_DXDATA_URL, route="overseas", retries=2)

    assert resp.status_code == 200
    assert resp.json() == {"fallback": True}
    assert proxy_calls == 1
    assert direct_calls == 1
    assert "s3cr3t" not in caplog.text
    assert "***@127.0.0.1:7890" in caplog.text


async def test_proxy_all_does_not_bypass_proxy_on_proxy_error() -> None:
    proxy_calls = 0
    direct_calls = 0

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        raise httpx.ProxyError("proxy down", request=request)

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        return httpx.Response(200)

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="proxy_all",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        with pytest.raises(httpx.ProxyError):
            await router.request("GET", DEFAULT_DXDATA_URL, route="overseas", retries=0)

    assert proxy_calls == 1
    assert direct_calls == 0


# ---------------------------------------------------------------------------
# Retry & exponential backoff tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status_code", [429, 502, 503, 504])
async def test_retry_on_transient_http_status_with_backoff(
    status_code: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("maimai_recommender_mcp.net.router.asyncio.sleep", fake_sleep)

    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(status_code, text="temporary")
        return httpx.Response(200, json={"ok": True})

    async with _mock_client(handler) as d_client:
        router = SmartHttpRouter(
            network_mode="direct",
            direct_client=d_client,
            backoff_base_sec=0.25,
        )
        resp = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=2)

    assert resp.status_code == 200
    assert attempts == 2
    assert sleeps == [0.25]


async def test_retry_on_timeout_and_exhaustion(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("maimai_recommender_mcp.net.router.asyncio.sleep", fake_sleep)

    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"recovered": True})

    async with _mock_client(handler) as d_client:
        router = SmartHttpRouter(
            network_mode="direct",
            direct_client=d_client,
            backoff_base_sec=0.5,
        )
        resp = await router.request("GET", f"{DF_BASE_URL}/chart_stats", route="domestic", retries=2)

    assert resp.json() == {"recovered": True}
    assert attempts == 3
    assert sleeps == [0.5, 1.0]

    # Exhausted timeout raises after retries + 1 attempts
    fail_attempts = 0

    def always_timeout(request: httpx.Request) -> httpx.Response:
        nonlocal fail_attempts
        fail_attempts += 1
        raise httpx.ReadTimeout("still down", request=request)

    sleeps.clear()
    async with _mock_client(always_timeout) as d_client:
        router = SmartHttpRouter(
            network_mode="direct",
            direct_client=d_client,
            backoff_base_sec=0.1,
        )
        with pytest.raises(httpx.ReadTimeout):
            await router.request("GET", f"{DF_BASE_URL}/chart_stats", route="domestic", retries=2)

    assert fail_attempts == 3
    assert sleeps == pytest.approx([0.1, 0.2])


async def test_non_retryable_404_not_retried() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(404, json={"message": "not found"})

    async with _mock_client(handler) as d_client:
        router = SmartHttpRouter(network_mode="direct", direct_client=d_client, backoff_base_sec=0.0)
        resp = await router.request("GET", f"{DF_BASE_URL}/missing", retries=2)

    assert resp.status_code == 404
    assert attempts == 1


# ---------------------------------------------------------------------------
# SOCKS5 client creation & trust_env=False isolation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "proxy_url",
    [
        "socks5://127.0.0.1:7897",
        "socks5h://127.0.0.1:7897",
        "http://127.0.0.1:7890",
    ],
)
async def test_lazy_clients_support_socks5_and_disable_trust_env(
    proxy_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://global-env-proxy:9999")
    async with SmartHttpRouter(network_mode="auto", overseas_proxy=proxy_url) as router:
        direct_client = router._get_direct_client()
        overseas_client = router._get_overseas_client()
        assert direct_client.trust_env is False
        assert overseas_client.trust_env is False
        assert direct_client is not overseas_client
        assert router._owns_direct is True
        assert router._owns_overseas is True

    assert direct_client.is_closed
    assert overseas_client.is_closed


# ---------------------------------------------------------------------------
# Adapter integration with SmartHttpRouter & respx
# ---------------------------------------------------------------------------


async def test_adapters_pass_correct_routes_to_router() -> None:
    direct_urls: list[str] = []
    proxy_urls: list[str] = []

    def direct_handler(request: httpx.Request) -> httpx.Response:
        direct_urls.append(str(request.url))
        if request.url.path.endswith("/music_data"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"songs": []})

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        proxy_urls.append(str(request.url))
        return httpx.Response(200, json={"songs": [], "tags": [], "tagSongs": [], "aliases": []})

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="auto",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        df = DivingFishAdapter(router=router)
        lxns = LxnsAdapter(router=router)
        dx = DXRatingAdapter(router=router)

        await df.fetch_catalog()
        await lxns.fetch_catalog()
        await dx.fetch_tags()

    assert direct_urls == [
        f"{DF_BASE_URL}/music_data",
        f"{DEFAULT_LXNS_BASE_URL}/song/list?notes=true",
    ]
    assert proxy_urls == [DEFAULT_DXDATA_URL]


@respx.mock
async def test_router_works_with_respx_mock() -> None:
    respx.get(f"{DF_BASE_URL}/music_data").mock(return_value=httpx.Response(200, json=[]))
    respx.get(DEFAULT_DXDATA_URL).mock(
        side_effect=[
            httpx.Response(502, text="bad gateway"),
            httpx.Response(200, json={"songs": [], "tags": [], "tagSongs": [], "aliases": []}),
        ]
    )

    async with SmartHttpRouter(
        network_mode="auto",
        overseas_proxy="socks5://127.0.0.1:7897",
        backoff_base_sec=0.0,
    ) as router:
        df = DivingFishAdapter(router=router)
        dx = DXRatingAdapter(router=router)
        cat_res = await df.fetch_catalog()
        tag_res = await dx.fetch_tags()

    assert cat_res == ([], None)
    assert tag_res == ([], None)


# ---------------------------------------------------------------------------
# Batch A: Settings visual/proxy fields, F-04 SSL context, F-03 symmetric fallback
# ---------------------------------------------------------------------------


def test_settings_batch_a_new_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ARCADE_PROXY",
        "CUSTOM_CA_BUNDLE",
        "DEFAULT_OUTPUT_FORMAT",
        "OUTPUT_DIR",
        "IMAGE_FORMAT",
        "COVER_BASE_URLS",
        "CARD_FONT_DIR",
        "AUTO_DOWNLOAD_FONTS",
    ):
        monkeypatch.delenv(var, raising=False)

    s = Settings(_env_file=None)
    assert s.arcade_proxy is None
    assert s.custom_ca_bundle is None
    assert s.default_output_format == "both"
    assert s.output_dir is None
    assert s.image_format == "auto"
    assert s.cover_base_urls is None
    assert s.card_font_dir is None
    assert s.auto_download_fonts is True

    monkeypatch.setenv("COVER_BASE_URLS", " https://a.example/covers/ , https://b.example/jackets , ")
    monkeypatch.setenv("DEFAULT_OUTPUT_FORMAT", "IMAGE")
    monkeypatch.setenv("IMAGE_FORMAT", "WEBP")
    monkeypatch.setenv("ARCADE_PROXY", " http://127.0.0.1:8888 ")
    monkeypatch.setenv("CUSTOM_CA_BUNDLE", " /tmp/corp-ca.pem ")
    monkeypatch.setenv("OUTPUT_DIR", " ~/maimai-cards ")
    monkeypatch.setenv("CARD_FONT_DIR", " ~/fonts ")
    monkeypatch.setenv("AUTO_DOWNLOAD_FONTS", "false")
    s_env = Settings(_env_file=None)
    assert s_env.cover_base_urls == ["https://a.example/covers", "https://b.example/jackets"]
    assert s_env.default_output_format == "image"
    assert s_env.image_format == "webp"
    assert s_env.arcade_proxy == "http://127.0.0.1:8888"
    assert s_env.custom_ca_bundle == "/tmp/corp-ca.pem"
    assert s_env.output_dir == Path("~/maimai-cards").expanduser()
    assert s_env.card_font_dir == Path("~/fonts").expanduser()
    assert s_env.auto_download_fonts is False

    # Blank values fall back cleanly without crashing
    s_blank = Settings(
        _env_file=None,
        arcade_proxy=" ",
        custom_ca_bundle="",
        default_output_format="",  # type: ignore[arg-type]
        output_dir="",  # type: ignore[arg-type]
        image_format="  ",  # type: ignore[arg-type]
        cover_base_urls=" , ",  # type: ignore[arg-type]
        card_font_dir=" ",  # type: ignore[arg-type]
        auto_download_fonts="",  # type: ignore[arg-type]
    )
    assert s_blank.arcade_proxy is None
    assert s_blank.custom_ca_bundle is None
    assert s_blank.default_output_format == "both"
    assert s_blank.output_dir is None
    assert s_blank.image_format == "auto"
    assert s_blank.cover_base_urls is None
    assert s_blank.card_font_dir is None
    assert s_blank.auto_download_fonts is True


def test_build_ssl_context_loads_certifi_and_custom_ca_bundles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ca_file_env = tmp_path / "env_ca.pem"
    ca_file_custom = tmp_path / "custom_ca.pem"
    ca_dir = tmp_path / "ca_dir"
    ca_file_env.write_text("dummy-env-ca", encoding="utf-8")
    ca_file_custom.write_text("dummy-custom-ca", encoding="utf-8")
    ca_dir.mkdir()

    loaded_calls: list[tuple[str | None, str | None]] = []

    class FakeSSLContext:
        def load_verify_locations(
            self,
            cafile: str | None = None,
            capath: str | None = None,
            cadata: Any = None,
        ) -> None:
            loaded_calls.append((cafile, capath))

    fake_ctx = FakeSSLContext()
    monkeypatch.setattr(ssl, "create_default_context", lambda purpose=None: fake_ctx)

    with caplog.at_level(logging.WARNING, logger="maimai_recommender_mcp.net.router"):
        ctx = build_ssl_context(
            str(ca_file_custom),
            environ={
                "SSL_CERT_FILE": str(ca_file_env),
                "SSL_CERT_DIR": str(ca_dir),
                "REQUESTS_CA_BUNDLE": str(tmp_path / "missing-ca.pem"),
            },
        )

    assert ctx is fake_ctx
    assert (certifi.where(), None) in loaded_calls
    assert (str(ca_file_custom), None) in loaded_calls
    assert (str(ca_file_env), None) in loaded_calls
    assert (None, str(ca_dir)) in loaded_calls
    assert any("missing-ca.pem" in rec.message for rec in caplog.records)

    # Also verify a real SSLContext loads certifi cleanly without errors.
    monkeypatch.undo()
    real_ctx = build_ssl_context(environ={"SSL_CERT_FILE": certifi.where()})
    assert isinstance(real_ctx, ssl.SSLContext)
    assert real_ctx.cert_store_stats()["x509_ca"] > 0


async def test_lazy_clients_receive_unified_ssl_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_verify: list[Any] = []
    real_async_client = httpx.AsyncClient

    def spy_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        seen_verify.append((kwargs.get("proxy"), kwargs.get("verify"), kwargs.get("trust_env")))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("maimai_recommender_mcp.net.router.httpx.AsyncClient", spy_client)

    custom_ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    async with SmartHttpRouter(
        network_mode="auto",
        overseas_proxy="http://127.0.0.1:7890",
        ssl_context=custom_ctx,
    ) as router:
        router._get_direct_client()
        router._get_overseas_client()

    assert seen_verify == [
        (None, custom_ctx, False),
        ("http://127.0.0.1:7890", custom_ctx, False),
    ]


async def test_auto_mode_domestic_ssl_wrong_version_falls_back_and_caches_host(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("maimai_recommender_mcp.net.router.time.monotonic", lambda: now[0])

    direct_calls = 0
    proxy_calls = 0

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        err = ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1007)")
        conn_err = httpx.ConnectError(str(err), request=request)
        conn_err.__cause__ = err
        raise conn_err

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        return httpx.Response(200, json={"via": "proxy", "call": proxy_calls})

    with caplog.at_level(logging.WARNING, logger="maimai_recommender_mcp.net.router"):
        async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
            router = SmartHttpRouter(
                network_mode="auto",
                overseas_proxy="http://bob:topsecret@127.0.0.1:7890",
                direct_client=d_client,
                overseas_client=p_client,
                domestic_fallback_ttl_sec=300.0,
                backoff_base_sec=0.0,
            )
            r1 = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=2)
            # Subsequent request to the same blocked host skips direct entirely.
            r2 = await router.request("GET", f"{DF_BASE_URL}/chart_stats", route="domestic", retries=2)
            # After TTL expires, direct is tried again (and falls back once more).
            now[0] += 301.0
            r3 = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=2)

    assert r1.json() == {"via": "proxy", "call": 1}
    assert r2.json() == {"via": "proxy", "call": 2}
    assert r3.json() == {"via": "proxy", "call": 3}
    assert direct_calls == 2  # initial failure + post-TTL probe (fail-fast, no retry loop)
    assert proxy_calls == 3
    assert "topsecret" not in caplog.text
    assert "***@127.0.0.1:7890" in caplog.text


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ConnectTimeout("connect timeout", request=req),
        lambda req: httpx.RemoteProtocolError("server disconnected", request=req),
        lambda req: httpx.ProxyError("proxy intercept", request=req),
        lambda req: ssl.SSLError("raw ssl error"),
    ],
)
async def test_auto_mode_domestic_other_errors_fall_back_to_proxy(
    exc_factory: Any,
) -> None:
    direct_calls = 0
    proxy_calls = 0

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        raise exc_factory(request)

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        return httpx.Response(200, json={"recovered": True})

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="auto",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        resp = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=2)

    assert resp.json() == {"recovered": True}
    assert direct_calls == 1
    assert proxy_calls == 1


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: ssl.SSLError("proxy ssl mismatch"),
        lambda req: httpx.ReadTimeout("proxy timed out", request=req),
    ],
)
async def test_auto_mode_overseas_ssl_and_timeout_fall_back_to_direct(
    exc_factory: Any,
) -> None:
    proxy_calls = 0
    direct_calls = 0

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        raise exc_factory(request)

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        return httpx.Response(200, json={"direct_fallback": True})

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="auto",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        resp = await router.request("GET", DEFAULT_DXDATA_URL, route="overseas", retries=2)

    assert resp.json() == {"direct_fallback": True}
    assert proxy_calls == 1
    assert direct_calls == 1


async def test_direct_and_proxy_all_never_cross_fallback_on_ssl_or_connect() -> None:
    direct_calls = 0
    proxy_calls = 0

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        raise ssl.SSLError("direct ssl failed")

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        raise httpx.ReadTimeout("proxy timed out", request=request)

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        direct_router = SmartHttpRouter(
            network_mode="direct",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        with pytest.raises(ssl.SSLError):
            await direct_router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=2)
        assert direct_calls == 1
        assert proxy_calls == 0

        proxy_router = SmartHttpRouter(
            network_mode="proxy_all",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            backoff_base_sec=0.0,
        )
        direct_calls = 0
        with pytest.raises(httpx.ReadTimeout):
            await proxy_router.request("GET", DEFAULT_DXDATA_URL, route="overseas", retries=0)
        assert proxy_calls == 1
        assert direct_calls == 0


async def test_cached_domestic_fallback_clears_entry_when_proxy_fails() -> None:
    direct_calls = 0
    proxy_calls = 0

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        if direct_calls == 1:
            raise httpx.ConnectError("direct blocked", request=request)
        return httpx.Response(200, json={"via": "direct_recovered"})

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        if proxy_calls == 1:
            return httpx.Response(200, json={"via": "proxy_ok"})
        raise httpx.ProxyError("proxy died", request=request)

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="auto",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            domestic_fallback_ttl_sec=300.0,
            backoff_base_sec=0.0,
        )
        r1 = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=0)
        assert r1.json() == {"via": "proxy_ok"}
        with pytest.raises(httpx.ProxyError):
            await router.request("GET", f"{DF_BASE_URL}/chart_stats", route="domestic", retries=0)
        # Cache entry cleared after proxy failure, so next request tries direct again.
        r3 = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=0)
        assert r3.json() == {"via": "direct_recovered"}
        assert direct_calls == 2
        assert proxy_calls == 2


async def test_failed_domestic_proxy_fallback_does_not_poison_host_cache() -> None:
    direct_calls = 0
    proxy_calls = 0

    def direct_handler(request: httpx.Request) -> httpx.Response:
        nonlocal direct_calls
        direct_calls += 1
        if direct_calls == 1:
            raise httpx.ConnectError("transient direct failure", request=request)
        return httpx.Response(200, json={"via": "direct_ok"})

    def proxy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal proxy_calls
        proxy_calls += 1
        raise httpx.ProxyError("proxy dead", request=request)

    async with _mock_client(direct_handler) as d_client, _mock_client(proxy_handler) as p_client:
        router = SmartHttpRouter(
            network_mode="auto",
            overseas_proxy="http://127.0.0.1:7890",
            direct_client=d_client,
            overseas_client=p_client,
            domestic_fallback_ttl_sec=300.0,
            backoff_base_sec=0.0,
        )
        # Call 1: direct fails transiently, proxy fallback also fails -> must NOT cache host!
        with pytest.raises(httpx.ProxyError):
            await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=0)
        assert router._domestic_proxy_fallback_until == {}

        # Call 2: tries direct first again and succeeds without hitting the dead proxy.
        r2 = await router.request("GET", f"{DF_BASE_URL}/music_data", route="domestic", retries=0)
        assert r2.json() == {"via": "direct_ok"}
        assert direct_calls == 2
        assert proxy_calls == 1
