"""Tests for LXNS developer/personal modes, O(1) title index, aliases, and Settings R-09/R-10."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

import maimai_recommender_mcp.adapters.lxns as lxns_mod
from maimai_recommender_mcp.adapters.lxns import (
    DEFAULT_LXNS_BASE_URL,
    LxnsAdapter,
    LxnsError,
    build_title_index,
)
from maimai_recommender_mcp.config import Settings
from maimai_recommender_mcp.data.rating import calc_chart_rating
from maimai_recommender_mcp.schema import CanonicalChart, ChartNotes


def _sample_charts_index() -> dict[str, list[CanonicalChart]]:
    charts = [
        CanonicalChart(
            chart_uid="8:sd:3",
            title="True Love Song",
            chart_type="sd",
            level_index=3,
            ds=12.4,
            is_new=False,
            notes=ChartNotes(tap=263, hold=14, slide=19, touch=0, break_=6),
            source_ids={"diving_fish": "8"},
        ),
        CanonicalChart(
            chart_uid="10030:dx:3",
            title="ネコ日和。",
            chart_type="dx",
            level_index=3,
            ds=13.7,
            is_new=True,
            notes=ChartNotes(tap=417, hold=8, slide=91, touch=41, break_=74),
            source_ids={"diving_fish": "10030"},
        ),
        CanonicalChart(
            chart_uid="10999:dx:3",
            title="Ｐａｎｄｏｒａ  Paradoxxx",
            chart_type="dx",
            level_index=3,
            ds=14.9,
            is_new=False,
            notes=ChartNotes(tap=700, hold=50, slide=100, touch=80, break_=60),
            source_ids={"diving_fish": "10999"},
        ),
    ]
    return {c.source_ids["diving_fish"]: [c] for c in charts}


# ---------------------------------------------------------------------------
# Settings tests (R-09 / R-10)
# ---------------------------------------------------------------------------


def test_settings_arcade_qr_and_lxns_personal_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DEFAULT_PROVIDER",
        "DIVING_FISH_USERNAME",
        "LXNS_FRIEND_CODE",
        "LXNS_TOKEN_TYPE",
        "ENABLE_LXNS_ALIASES",
        "ALIASES_TTL_SEC",
    ):
        monkeypatch.delenv(var, raising=False)

    s_default = Settings(_env_file=None)
    assert s_default.default_provider == "diving_fish"
    assert s_default.lxns_token_type == "developer"
    assert s_default.enable_lxns_aliases is True
    assert s_default.aliases_ttl_sec == 86400

    s_qr = Settings(
        _env_file=None,
        default_provider="ARCADE_QR",  # type: ignore[arg-type]
        lxns_token_type="PERSONAL",  # type: ignore[arg-type]
        aliases_ttl_sec="",  # type: ignore[arg-type]
    )
    assert s_qr.default_provider == "arcade_qr"
    assert s_qr.default_account_key == "arcade_qr:default"
    assert s_qr.lxns_token_type == "personal"
    assert s_qr.aliases_ttl_sec == 86400

    # Blank enums revert to defaults
    s_blank = Settings(
        _env_file=None,
        default_provider="",  # type: ignore[arg-type]
        lxns_token_type="  ",  # type: ignore[arg-type]
    )
    assert s_blank.default_provider == "diving_fish"
    assert s_blank.lxns_token_type == "developer"


# ---------------------------------------------------------------------------
# LxnsAdapter developer vs personal modes (R-09)
# ---------------------------------------------------------------------------


@respx.mock
async def test_lxns_developer_mode_uses_authorization_and_maimai_player_path() -> None:
    source_idx = _sample_charts_index()
    bests_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123456/bests").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "standard": [
                        {
                            "id": 8,
                            "song_name": "True Love Song",
                            "type": "standard",
                            "level_index": 3,
                            "achievements": 100.5,
                            "dx_score": 1500,
                        }
                    ],
                    "dx": [],
                }
            },
        )
    )
    scores_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123456/scores").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 8,
                        "song_name": "True Love Song",
                        "type": "standard",
                        "level_index": 3,
                        "achievements": 100.5,
                        "dx_score": 1500,
                    }
                ]
            },
        )
    )

    adapter = LxnsAdapter(
        friend_code="123456",
        api_token="dev-secret",
        token_type="developer",
    )
    snap = await adapter.fetch_player_snapshot(charts_by_source_id=source_idx)
    assert snap.account_key == "lxns:123456"
    assert snap.is_full_records is True
    assert bests_route.calls[0].request.headers["Authorization"] == "dev-secret"
    assert "X-User-Token" not in bests_route.calls[0].request.headers
    assert scores_route.calls[0].request.headers["Authorization"] == "dev-secret"


@respx.mock
async def test_lxns_personal_mode_uses_user_token_and_user_endpoint() -> None:
    source_idx = _sample_charts_index()
    user_base = "https://maimai.lxns.net/api/v0/user/maimai"
    bests_route = respx.get(f"{user_base}/player/bests").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "standard": [
                        {
                            "id": 8,
                            "song_name": "True Love Song",
                            "type": "standard",
                            "level_index": 3,
                            "achievements": 100.6,
                            "dx_score": 1600,
                        }
                    ],
                    "dx": [
                        {
                            "id": 30,
                            "song_name": "ネコ日和。",
                            "type": "dx",
                            "level_index": 3,
                            "achievements": 100.1,
                            "dx_score": 2100,
                        }
                    ],
                }
            },
        )
    )
    scores_route = respx.get(f"{user_base}/player/scores").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 8,
                        "song_name": "True Love Song",
                        "type": "standard",
                        "level_index": 3,
                        "achievements": 100.6,
                        "dx_score": 1600,
                    },
                    {
                        # Non-matching song ID resolved via O(1) normalized title fallback
                        "id": 9999,
                        "song_name": "pandora paradoxxx",
                        "type": "dx",
                        "level_index": 3,
                        "achievements": 99.8,
                        "dx_score": 2500,
                    },
                ]
            },
        )
    )
    peer_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/777888/bests").mock(
        return_value=httpx.Response(
            200,
            json={"data": {"standard": [], "dx": []}},
        )
    )

    # Works even without friend_code in personal mode
    adapter = LxnsAdapter(
        api_token="personal-tok",
        token_type="personal",
    )
    assert adapter.user_base_url == user_base
    snap = await adapter.fetch_player_snapshot(charts_by_source_id=source_idx)
    assert snap.account_key == "lxns:personal"
    assert snap.is_full_records is True
    assert bests_route.calls[0].request.headers["X-User-Token"] == "personal-tok"
    assert "Authorization" not in bests_route.calls[0].request.headers
    assert scores_route.calls[0].request.headers["X-User-Token"] == "personal-tok"
    by_uid = {s.chart_uid: s for s in snap.scores}
    assert set(by_uid.keys()) == {"8:sd:3", "10030:dx:3", "10999:dx:3"}
    assert by_uid["10999:dx:3"].official_rating == calc_chart_rating(14.9, 99.8)

    # Peer bests always uses public /api/v0/maimai/player/{fc}/bests without leaking X-User-Token
    peer_snap = await adapter.fetch_peer_bests("777888", charts_by_source_id=source_idx)
    assert peer_snap.account_key == "lxns:777888"
    assert "X-User-Token" not in peer_route.calls[0].request.headers
    assert "Authorization" not in peer_route.calls[0].request.headers


@respx.mock
async def test_lxns_title_index_built_once_per_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    source_idx = _sample_charts_index()
    build_calls = 0
    real_build = build_title_index

    def counting_build(charts_by_source_id: dict[str, list[CanonicalChart]] | None) -> Any:
        nonlocal build_calls
        build_calls += 1
        return real_build(charts_by_source_id)

    monkeypatch.setattr(lxns_mod, "build_title_index", counting_build)

    respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123/bests").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "standard": [
                        {"id": 9001, "song_name": "true love song", "type": "standard", "level_index": 3, "achievements": 100.0},
                        {"id": 9002, "song_name": "PANDORA paradoxxx", "type": "dx", "level_index": 3, "achievements": 99.5},
                    ],
                    "dx": [],
                }
            },
        )
    )
    respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123/scores").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"id": 9003, "song_name": "ネコ日和。", "type": "dx", "level_index": 3, "achievements": 99.9},
                    {"id": 9004, "song_name": "  true   love   song ", "type": "standard", "level_index": 3, "achievements": 100.2},
                ]
            },
        )
    )

    adapter = LxnsAdapter(friend_code="123", api_token="dev-tok", token_type="developer")
    snap = await adapter.fetch_player_snapshot(charts_by_source_id=source_idx)
    assert build_calls == 1
    by_uid = {s.chart_uid: s for s in snap.scores}
    assert set(by_uid.keys()) == {"8:sd:3", "10999:dx:3", "10030:dx:3"}
    assert by_uid["8:sd:3"].achievement == pytest.approx(100.2)


# ---------------------------------------------------------------------------
# LXNS public CN alias fetcher (R-09)
# ---------------------------------------------------------------------------


@respx.mock
async def test_lxns_fetch_aliases_parses_dedupes_and_handles_304() -> None:
    route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/alias/list").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "aliases": [
                        {"song_id": 8, "aliases": ["真爱歌", "真爱", "真爱歌", "  "]},
                        {"song_id": 30, "aliases": ["猫日和"]},
                        {"song_id": 834, "aliases": ["白潘", "黑潘"]},
                        {"song_id": None, "aliases": ["ignored"]},
                    ]
                },
                headers={"ETag": '"alias-v1"'},
            ),
            httpx.Response(304),
            httpx.Response(200, json={"unexpected": True}),
        ]
    )

    adapter = LxnsAdapter(api_token="must-not-be-sent", token_type="personal")
    result = await adapter.fetch_aliases()
    assert result is not None
    aliases_map, etag = result
    assert etag == '"alias-v1"'
    assert aliases_map == {
        "8": ["真爱歌", "真爱"],
        "30": ["猫日和"],
        "834": ["白潘", "黑潘"],
    }
    assert "Authorization" not in route.calls[0].request.headers
    assert "X-User-Token" not in route.calls[0].request.headers

    cached = await adapter.fetch_aliases(etag='"alias-v1"')
    assert cached is None
    assert route.calls[1].request.headers["If-None-Match"] == '"alias-v1"'

    with pytest.raises(LxnsError, match="aliases"):
        await adapter.fetch_aliases()


def test_lxns_custom_mirror_user_base_url() -> None:
    adapter = LxnsAdapter(
        base_url="https://mirror.example.cn/lxns/api/v0/maimai/",
        api_token="tok",
        token_type="personal",
    )
    assert adapter.base_url == "https://mirror.example.cn/lxns/api/v0/maimai"
    assert adapter.user_base_url == "https://mirror.example.cn/lxns/api/v0/user/maimai"
