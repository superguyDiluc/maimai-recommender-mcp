"""Unit tests for Batch B Track 1: cover assets, DXRating imageName, fonts, and resvg rasterizer."""

from __future__ import annotations

import base64
import io
import os
import stat
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from PIL import Image

from maimai_recommender_mcp.adapters.diving_fish import (
    DEFAULT_BASE_URL as DF_BASE_URL,
    DivingFishAdapter,
)
from maimai_recommender_mcp.adapters.dxrating import (
    DEFAULT_DXDATA_URL,
    DXRatingAdapter,
)
from maimai_recommender_mcp.data.merger import (
    CACHE_KEY_DF_CATALOG,
    CACHE_KEY_DF_STATS,
    CACHE_KEY_DXRATING_TAGS,
    CatalogMerger,
)
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.net.router import RouteKind, SmartHttpRouter
from maimai_recommender_mcp.schema import CanonicalChart, ChartNotes, make_chart_uid
from maimai_recommender_mcp.viz.assets import (
    DEFAULT_NEGATIVE_TTL_SEC,
    CoverCache,
    FontDownloadSpec,
    FontManager,
    build_cover_candidates,
    encode_cover_data_uri,
    load_cover_data_uris,
    resolve_cover_ids,
)
from maimai_recommender_mcp.viz.renderer import (
    SvgRasterizer,
    contains_cjk,
)


def _make_png_bytes(
    size: tuple[int, int] = (256, 256),
    color: tuple[int, ...] = (56, 189, 248),
    mode: str = "RGB",
) -> bytes:
    img = Image.new(mode, size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_chart(
    *,
    song_id: str = "11663",
    chart_type: str = "dx",
    level_index: int = 3,
    source_ids: dict[str, str] | None = None,
    title: str = "系ぎて",
) -> CanonicalChart:
    return CanonicalChart(
        chart_uid=make_chart_uid(song_id, chart_type, level_index),  # type: ignore[arg-type]
        title=title,
        chart_type=chart_type,  # type: ignore[arg-type]
        level_index=level_index,
        ds=14.6,
        notes=ChartNotes.from_raw_list([400, 50, 100, 40, 30]),
        source_ids=source_ids if source_ids is not None else {"diving_fish": song_id},
    )


# ---------------------------------------------------------------------------
# Cover ID resolution & 4-source fallback chain
# ---------------------------------------------------------------------------


def test_resolve_cover_ids_dx_sd_lxns_and_fallbacks() -> None:
    dx_chart = _make_chart(
        song_id="11663",
        chart_type="dx",
        source_ids={"diving_fish": "11663", "dxrating_image": "deadbeef1234"},
    )
    assert resolve_cover_ids(dx_chart) == ("1663", "1663", "11663", "deadbeef1234")

    sd_chart = _make_chart(song_id="834", chart_type="sd", source_ids={"diving_fish": "834"})
    assert resolve_cover_ids(sd_chart) == ("834", "834", "834", None)

    lxns_only = _make_chart(song_id="11005", chart_type="dx", source_ids={"lxns": "11005"})
    assert resolve_cover_ids(lxns_only) == ("1005", "1005", None, None)

    no_ids = _make_chart(song_id="custom_x", chart_type="sd", source_ids={})
    assert resolve_cover_ids(no_ids) == ("custom_x:sd:3", None, None, None)

    # Unsafe imageName with path traversal must be ignored.
    bad_img = _make_chart(
        song_id="834",
        chart_type="sd",
        source_ids={"diving_fish": "834", "dxrating_image": "../secret"},
    )
    assert resolve_cover_ids(bad_img) == ("834", "834", "834", None)


def test_build_cover_candidates_priority_order_and_custom_templates() -> None:
    dx_chart = _make_chart(
        song_id="11663",
        chart_type="dx",
        source_ids={"diving_fish": "11663", "dxrating_image": "abcdef012345"},
    )
    candidates = build_cover_candidates(
        dx_chart,
        custom_base_urls=[
            "https://mirror.example.com/covers/{df_id_5}_{base_id}_{base_id_5}_{df_id}_{image_name}.png",
            "https://www.diving-fish.com/custom/{base_id}.png",
        ],
    )
    assert candidates == [
        ("https://mirror.example.com/covers/11663_1663_01663_11663_abcdef012345.png", "overseas"),
        ("https://www.diving-fish.com/custom/1663.png", "domestic"),
        ("https://assets2.lxns.net/maimai/jacket/1663.png", "domestic"),
        ("https://www.diving-fish.com/covers/11663.png", "domestic"),
        ("https://www.diving-fish.com/covers/01663.png", "domestic"),
        ("https://shama.dxrating.net/images/cover/v2/abcdef012345.jpg", "overseas"),
    ]

    # SD chart omits duplicate base 5-digit entry and preserves explicit .png extension.
    sd_chart = _make_chart(
        song_id="834",
        chart_type="sd",
        source_ids={"diving_fish": "834", "dxrating_image": "already_ext.png"},
    )
    assert build_cover_candidates(sd_chart) == [
        ("https://assets2.lxns.net/maimai/jacket/834.png", "domestic"),
        ("https://www.diving-fish.com/covers/00834.png", "domestic"),
        ("https://shama.dxrating.net/images/cover/v2/already_ext.png", "overseas"),
    ]


# ---------------------------------------------------------------------------
# CoverCache: 4-source fallback, disk hit, dedupe, negative cache, transient errors
# ---------------------------------------------------------------------------


@respx.mock
async def test_cover_cache_fallback_to_dxrating_resize_and_disk_hit(tmp_path: Path) -> None:
    chart_mas = _make_chart(
        song_id="11663",
        chart_type="dx",
        level_index=3,
        source_ids={"diving_fish": "11663", "dxrating_image": "hash1663"},
    )
    chart_rem = _make_chart(
        song_id="11663",
        chart_type="dx",
        level_index=4,
        source_ids={"diving_fish": "11663", "dxrating_image": "hash1663"},
    )

    lxns_route = respx.get("https://assets2.lxns.net/maimai/jacket/1663.png").mock(
        return_value=httpx.Response(404)
    )
    df_full_route = respx.get("https://www.diving-fish.com/covers/11663.png").mock(
        return_value=httpx.Response(404)
    )
    df_base_route = respx.get("https://www.diving-fish.com/covers/01663.png").mock(
        return_value=httpx.Response(404)
    )
    dx_route = respx.get("https://shama.dxrating.net/images/cover/v2/hash1663.jpg").mock(
        return_value=httpx.Response(200, content=_make_png_bytes((320, 240), (14, 165, 233, 200), "RGBA"))
    )

    with SQLiteStore(tmp_path / "cache.db") as store:
        async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
            cache = CoverCache(tmp_path, store=store, router=router)
            paths = await cache.prefetch_covers([chart_mas, chart_rem])

        # Both difficulties deduplicated to one download sequence and share the same file.
        assert len(lxns_route.calls) == 1
        assert len(df_full_route.calls) == 1
        assert len(df_base_route.calls) == 1
        assert len(dx_route.calls) == 1

        p_mas = paths[chart_mas.chart_uid]
        p_rem = paths[chart_rem.chart_uid]
        assert p_mas is not None and p_mas == p_rem
        assert p_mas.name == "1663.png"
        if os.name == "posix":
            assert stat.S_IMODE(p_mas.stat().st_mode) == 0o600

        with Image.open(p_mas) as img:
            assert img.size == (192, 192)
            assert img.mode == "RGBA"

        row = store.get_cover_cache("1663")
        assert row is not None and row.status == "ok"
        assert store.is_cover_negative_cached("1663") is False

        # Second prefetch hits disk cache with zero HTTP requests.
        uris = load_cover_data_uris(paths)
        assert uris[chart_mas.chart_uid].startswith("data:image/png;base64,")
        assert uris[chart_mas.chart_uid] == encode_cover_data_uri(p_mas)

        async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
            cache = CoverCache(tmp_path, store=store, router=router)
            paths2 = await cache.prefetch_covers([chart_mas])
        assert paths2[chart_mas.chart_uid] == p_mas
        assert len(lxns_route.calls) == 1


@respx.mock
async def test_cover_cache_negative_caches_404_only_and_expires(tmp_path: Path) -> None:
    chart = _make_chart(
        song_id="11999",
        chart_type="dx",
        source_ids={"diving_fish": "11999"},
    )
    lxns_route = respx.get("https://assets2.lxns.net/maimai/jacket/1999.png").mock(
        side_effect=[
            httpx.Response(404),
            httpx.Response(200, content=_make_png_bytes((200, 200))),
        ]
    )
    df_full_route = respx.get("https://www.diving-fish.com/covers/11999.png").mock(
        return_value=httpx.Response(404)
    )
    df_base_route = respx.get("https://www.diving-fish.com/covers/01999.png").mock(
        return_value=httpx.Response(410)
    )

    with SQLiteStore(tmp_path / "neg.db") as store:
        async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
            cache = CoverCache(tmp_path, store=store, router=router)
            res1 = await cache.prefetch_covers([chart])
            assert res1[chart.chart_uid] is None
            assert store.is_cover_negative_cached("1999") is True
            entry = store.get_cover_cache("1999")
            assert entry is not None and entry.ttl_sec == DEFAULT_NEGATIVE_TTL_SEC
            assert len(lxns_route.calls) == 1
            assert len(df_full_route.calls) == 1
            assert len(df_base_route.calls) == 1

            # Second call within TTL makes ZERO HTTP requests.
            res2 = await cache.prefetch_covers([chart])
            assert res2[chart.chart_uid] is None
            assert len(lxns_route.calls) == 1

            # Expire negative cache TTL -> retries and succeeds!
            store.set_cover_cache(
                "1999",
                status="not_found",
                file_path=None,
                ttl_sec=60,
                updated_at=time.time() - 120,
            )
            res3 = await cache.prefetch_covers([chart])
            assert res3[chart.chart_uid] is not None
            assert len(lxns_route.calls) == 2
            assert store.is_cover_negative_cached("1999") is False


@respx.mock
async def test_cover_cache_does_not_negative_cache_transient_errors(tmp_path: Path) -> None:
    chart = _make_chart(song_id="777", chart_type="sd", source_ids={"diving_fish": "777"})
    lxns_route = respx.get("https://assets2.lxns.net/maimai/jacket/777.png").mock(
        side_effect=[
            httpx.Response(502),
            httpx.Response(200, content=b"<html>not an image</html>"),
            httpx.Response(200, content=_make_png_bytes()),
        ]
    )
    df_route = respx.get("https://www.diving-fish.com/covers/00777.png").mock(
        side_effect=[
            httpx.ReadTimeout("timeout"),
            httpx.Response(404),
        ]
    )

    with SQLiteStore(tmp_path / "transient.db") as store:
        async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
            cache = CoverCache(tmp_path, store=store, router=router)

            r1 = await cache.prefetch_covers([chart])
            assert r1[chart.chart_uid] is None
            assert store.get_cover_cache("777") is None

            r2 = await cache.prefetch_covers([chart])
            assert r2[chart.chart_uid] is None
            assert store.get_cover_cache("777") is None

            r3 = await cache.prefetch_covers([chart])
            assert r3[chart.chart_uid] is not None
            assert len(lxns_route.calls) == 3
            assert len(df_route.calls) == 2


def test_store_cover_cache_validation() -> None:
    with SQLiteStore(":memory:") as store:
        with pytest.raises(ValueError, match="Invalid cover_cache status"):
            store.set_cover_cache("123", status="bad", ttl_sec=60)


# ---------------------------------------------------------------------------
# DXRating imageName extraction & CatalogMerger persistence
# ---------------------------------------------------------------------------


@respx.mock
async def test_dxrating_image_name_extraction_and_merger_persistence() -> None:
    music_data = [
        {
            "id": "10030",
            "title": "ネコ日和。",
            "type": "DX",
            "ds": [2.0, 6.5, 9.5, 13.7],
            "level": ["2", "6", "9", "13+"],
            "cids": [1, 2, 3, 4],
            "charts": [
                {"notes": [100, 2, 10, 5, 10], "charter": "x"},
                {"notes": [180, 4, 20, 10, 20], "charter": "y"},
                {"notes": [250, 6, 40, 20, 30], "charter": "z"},
                {"notes": [417, 8, 91, 41, 74], "charter": "サファ太"},
            ],
            "basic_info": {
                "title": "ネコ日和。",
                "artist": "Kai",
                "genre": "舞萌",
                "bpm": 171,
                "from": "PRiSM",
                "is_new": True,
            },
        }
    ]
    dxdata = {
        "schemaVersion": 1,
        "tags": [],
        "tagSongs": [],
        "aliases": [],
        "songs": [
            {
                "id": "dsng_10030",
                "title": "ネコ日和。",
                "imageName": "sha256_nekobiyori",
                "sheets": [
                    {
                        "id": "dsht_10030_mas",
                        "type": "dx",
                        "difficulty": "master",
                        "internalId": 10030,
                    }
                ],
            }
        ],
    }

    parsed = DXRatingAdapter().parse_dxdata(dxdata)
    assert len(parsed) == 1
    assert parsed[0].image_name == "sha256_nekobiyori"
    assert parsed[0].tags == []
    assert parsed[0].aliases == []

    respx.get(f"{DF_BASE_URL}/music_data").mock(
        side_effect=[
            httpx.Response(200, json=music_data, headers={"ETag": '"c1"'}),
            httpx.Response(200, json=music_data, headers={"ETag": '"c2"'}),
        ]
    )
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        side_effect=[
            httpx.Response(200, json={"charts": {}}, headers={"ETag": '"s1"'}),
            httpx.Response(304),
        ]
    )
    respx.get(DEFAULT_DXDATA_URL).mock(
        side_effect=[
            httpx.Response(200, json=dxdata, headers={"ETag": '"d1"'}),
            httpx.Response(304),
        ]
    )

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(store, DivingFishAdapter(), DXRatingAdapter())
        r1 = await merger.sync()
        assert r1.tags_matched_charts == 0  # imageName alone does not inflate tag rate
        ch = store.get_chart("10030:dx:3")
        assert ch is not None
        assert ch.source_ids["dxrating_image"] == "sha256_nekobiyori"

        # Expire catalog + tags; catalog updates while tags returns 304 -> imageName preserved!
        for k in (CACHE_KEY_DF_CATALOG, CACHE_KEY_DF_STATS, CACHE_KEY_DXRATING_TAGS):
            store.set_cache_meta(k, etag='"old"', ttl_sec=0, updated_at=0.0)
        await merger.sync()
        ch_after = store.get_chart("10030:dx:3")
        assert ch_after is not None
        assert ch_after.source_ids["dxrating_image"] == "sha256_nekobiyori"


# ---------------------------------------------------------------------------
# FontManager priority & mocked download
# ---------------------------------------------------------------------------


async def test_font_manager_priority_explicit_over_cached_and_download(tmp_path: Path) -> None:
    explicit_font = tmp_path / "explicit.otf"
    explicit_font.write_bytes(b"OTTOdummy-explicit")
    card_font_dir = tmp_path / "card_fonts"
    card_font_dir.mkdir()
    extra_font = card_font_dir / "bold.ttf"
    extra_font.write_bytes(b"\x00\x01\x00\x00dummy-bold")

    cached_dir = tmp_path / "data" / "assets" / "fonts"
    cached_dir.mkdir(parents=True)
    (cached_dir / "cached.otf").write_bytes(b"OTTOdummy-cached")

    fm = FontManager(
        tmp_path / "data",
        radar_font_path=str(explicit_font),
        card_font_dir=card_font_dir,
        auto_download_fonts=True,
    )
    fonts = await fm.ensure_fonts()
    assert fonts == [str(explicit_font.resolve()), str(extra_font.resolve())]
    assert fm.get_cached_font_files() == fonts

    # Without explicit paths, cached downloaded fonts beat download.
    fm_cached = FontManager(tmp_path / "data", auto_download_fonts=True)
    assert await fm_cached.ensure_fonts() == [str((cached_dir / "cached.otf").resolve())]


@respx.mock
async def test_font_manager_download_mirror_fallback_and_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("maimai_recommender_mcp.viz.assets.SYSTEM_CJK_FONT_CANDIDATES", ())
    monkeypatch.setattr("maimai_recommender_mcp.viz.assets._fc_match_font", lambda _pat: None)

    sources = (
        FontDownloadSpec(
            filename="TestCJK-Regular.otf",
            urls=(
                ("https://primary.example.com/TestCJK-Regular.otf", "overseas"),
                ("https://mirror.example.com/TestCJK-Regular.otf", "overseas"),
            ),
        ),
    )

    # Disabled auto-download makes 0 requests and returns [].
    fm_off = FontManager(
        tmp_path / "off",
        auto_download_fonts=False,
        font_sources=sources,
    )
    assert await fm_off.ensure_fonts() == []

    # Primary returns bad HTML 200 (fails magic-byte check) -> falls back to mirror.
    primary_route = respx.get("https://primary.example.com/TestCJK-Regular.otf").mock(
        return_value=httpx.Response(200, content=b"<html>error page</html>")
    )
    mirror_route = respx.get("https://mirror.example.com/TestCJK-Regular.otf").mock(
        return_value=httpx.Response(200, content=b"OTTO" + b"\x00" * 64)
    )

    async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
        fm = FontManager(
            tmp_path / "dl",
            auto_download_fonts=True,
            router=router,
            font_sources=sources,
        )
        fonts = await fm.ensure_fonts()
        assert len(fonts) == 1
        saved = Path(fonts[0])
        assert saved.name == "TestCJK-Regular.otf"
        assert saved.is_file()
        if os.name == "posix":
            assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert len(primary_route.calls) == 1
        assert len(mirror_route.calls) == 1

        # Second call returns cached in-memory result with zero extra HTTP requests.
        assert await fm.ensure_fonts() == fonts
        assert len(mirror_route.calls) == 1


@respx.mock
async def test_font_manager_cooldown_on_failed_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("maimai_recommender_mcp.viz.assets.SYSTEM_CJK_FONT_CANDIDATES", ())
    monkeypatch.setattr("maimai_recommender_mcp.viz.assets._fc_match_font", lambda _pat: None)

    sources = (
        FontDownloadSpec(
            filename="Missing.otf",
            urls=(("https://down.example.com/Missing.otf", "overseas"),),
        ),
    )
    route = respx.get("https://down.example.com/Missing.otf").mock(
        return_value=httpx.Response(503)
    )
    async with SmartHttpRouter(network_mode="direct", default_retries=0) as router:
        fm = FontManager(
            tmp_path / "fail",
            auto_download_fonts=True,
            router=router,
            font_sources=sources,
            download_retry_cooldown_sec=300.0,
        )
        assert await fm.ensure_fonts() == []
        assert await fm.ensure_fonts() == []
        assert len(route.calls) == 1
        assert not (tmp_path / "fail" / "assets" / "fonts").exists()


# ---------------------------------------------------------------------------
# SvgRasterizer: PNG/WebP auto switching, CJK SVG fallback, file saving
# ---------------------------------------------------------------------------


def test_svg_rasterizer_cjk_fallback_and_ascii_png() -> None:
    assert contains_cjk("个人天赋树") is True
    assert contains_cjk("ホラフキパペット") is True
    assert contains_cjk("MAIMAI DX 15000") is False

    rasterizer = SvgRasterizer()
    cjk_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="120">'
        '<text x="10" y="60">系ぎて 个人天赋树</text></svg>'
    )
    fallback = rasterizer.rasterize_sync(cjk_svg, font_files=(), image_format="webp")
    assert fallback.mime_type == "image/svg+xml"
    assert fallback.width == 320
    assert fallback.height == 120
    assert fallback.data.decode("utf-8") == cjk_svg

    ascii_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="80" viewBox="0 0 160 80">'
        '<rect width="160" height="80" fill="#38bdf8"/>'
        '<circle cx="80" cy="40" r="24" fill="#ffffff"/></svg>'
    )
    png_res = rasterizer.rasterize_sync(
        ascii_svg,
        font_files=(),
        image_format="auto",
        max_png_bytes=1_200_000,
    )
    assert png_res.mime_type == "image/png"
    assert (png_res.width, png_res.height) == (160, 80)
    assert png_res.data[:8] == b"\x89PNG\r\n\x1a\n"

    auto_webp = rasterizer.rasterize_sync(
        ascii_svg,
        font_files=(),
        image_format="auto",
        max_png_bytes=1,  # force auto-switch to WebP
    )
    assert auto_webp.mime_type == "image/webp"
    assert auto_webp.data[:4] == b"RIFF" and auto_webp.data[8:12] == b"WEBP"

    explicit_webp = rasterizer.rasterize_sync(
        ascii_svg,
        font_files=(),
        image_format="webp",
    )
    assert explicit_webp.mime_type == "image/webp"


async def test_svg_rasterizer_async_render_and_save(tmp_path: Path) -> None:
    rasterizer = SvgRasterizer()
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
        '<rect width="120" height="60" fill="#0ea5e9"/></svg>'
    )
    out_dir = tmp_path / "renders"
    res = await rasterizer.render(
        svg,
        save_to_dir=out_dir,
        filename_stem="../../evil/card_name",
    )
    assert res.mime_type == "image/png"
    assert res.saved_path is not None
    assert res.saved_path.parent == out_dir.resolve()
    assert res.saved_path.suffix == ".png"
    assert res.saved_path.read_bytes() == res.data
    if os.name == "posix":
        assert stat.S_IMODE(res.saved_path.stat().st_mode) == 0o600
