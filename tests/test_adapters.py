"""Comprehensive mocked unit tests for all channel adapters and CatalogMerger."""

from __future__ import annotations

import base64
import importlib
import json
import os
import stat
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from maimai_recommender_mcp.adapters.arcade_qr import (
    ArcadeDependencyError,
    ArcadeQrAdapter,
    ArcadeQrError,
    extract_sgwcmaid_code,
)
from maimai_recommender_mcp.adapters.diving_fish import (
    DEFAULT_BASE_URL as DF_BASE_URL,
    DivingFishAdapter,
    DivingFishError,
)
from maimai_recommender_mcp.adapters.dxrating import (
    DEFAULT_DXDATA_URL,
    DXRatingAdapter,
    normalize_title,
)
from maimai_recommender_mcp.adapters.lxns import (
    DEFAULT_LXNS_BASE_URL,
    LxnsAdapter,
    LxnsError,
)
from maimai_recommender_mcp.data.merger import (
    CACHE_KEY_DF_CATALOG,
    CACHE_KEY_DF_STATS,
    CACHE_KEY_DXRATING_TAGS,
    CatalogMerger,
    build_source_id_index,
)
from maimai_recommender_mcp.data.rating import calc_chart_rating
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.schema import CanonicalChart, ChartNotes


def _sample_music_data() -> list[dict[str, Any]]:
    return [
        {
            "id": "8",
            "title": "True Love Song",
            "type": "SD",
            "ds": [5.0, 7.2, 10.2, 12.4],
            "level": ["5", "7", "10", "12"],
            "cids": [1, 2, 3, 4],
            "charts": [
                {"notes": [100, 5, 10, 2], "charter": "a"},
                {"notes": [150, 8, 12, 3], "charter": "b"},
                {"notes": [200, 10, 15, 4], "charter": "c"},
                {"notes": [263, 14, 19, 6], "charter": "ニャイン"},
            ],
            "basic_info": {
                "title": "True Love Song",
                "artist": "Kai",
                "genre": "舞萌",
                "bpm": 150,
                "release_date": "",
                "from": "maimai",
                "is_new": False,
            },
        },
        {
            "id": "10030",
            "title": "ネコ日和。",
            "type": "DX",
            "ds": [2.0, 6.5, 9.5, 13.7],
            "level": ["2", "6", "9", "13+"],
            "cids": [9277, 9278, 9279, 9280],
            "charts": [
                {"notes": [100, 2, 10, 5, 10], "charter": "x"},
                {"notes": [180, 4, 20, 10, 20], "charter": "y"},
                {"notes": [250, 6, 40, 20, 30], "charter": "z"},
                {"notes": [417, 8, 91, 41, 74], "charter": "サファ太"},
            ],
            "basic_info": {
                "title": "ネコ日和。",
                "artist": "Kai/能登有沙",
                "genre": "舞萌",
                "bpm": 171,
                "release_date": "",
                "from": "maimai でらっくす PRiSM PLUS",
                "is_new": True,
            },
        },
        # Duplicate title edge case (different song ID)
        {
            "id": "10008",
            "title": "True Love Song",
            "type": "DX",
            "ds": [4.0, 7.0, 10.5, 13.2],
            "level": ["4", "7", "10+", "13"],
            "cids": [101, 102, 103, 104],
            "charts": [
                {"notes": [120, 5, 10, 10, 4], "charter": "m"},
                {"notes": [180, 8, 15, 12, 6], "charter": "m"},
                {"notes": [260, 10, 20, 20, 10], "charter": "m"},
                {"notes": [350, 12, 30, 25, 15], "charter": "m"},
            ],
            "basic_info": {
                "title": "True Love Song",
                "artist": "Kai",
                "genre": "舞萌",
                "bpm": 0,  # falsy zero BPM -> None
                "release_date": "",
                "from": "maimai でらっくす",
                "is_new": False,
            },
        },
        # Utage by genre & id >= 100000
        {
            "id": "100001",
            "title": "[協] Sample Utage",
            "type": "DX",
            "ds": [13.5],
            "level": ["13+?"],
            "cids": [99999],
            "charts": [{"notes": [500, 10, 50, 30, 20], "charter": "宴"}],
            "basic_info": {
                "title": "[協] Sample Utage",
                "artist": "Test",
                "genre": "宴会場",
                "bpm": 180,
                "release_date": "",
                "from": "maimai でらっくす",
                "is_new": False,
            },
        },
        # Utage by genre even if id < 100000
        {
            "id": "99999",
            "title": "[光] Genre Utage",
            "type": "DX",
            "ds": [12.0],
            "level": ["12?"],
            "cids": [99998],
            "charts": [{"notes": [300, 10, 20, 10, 5], "charter": "宴"}],
            "basic_info": {
                "title": "[光] Genre Utage",
                "artist": "Test",
                "genre": "宴会場",
                "bpm": 140,
                "release_date": "",
                "from": "maimai でらっくす",
                "is_new": False,
            },
        },
    ]


def _sample_chart_stats() -> dict[str, Any]:
    # dist len 14: idx 12 = SSS, idx 13 = SSS+
    return {
        "charts": {
            "8": [
                {},
                {},
                {},
                {
                    "cnt": 1000.0,
                    "diff": "12",
                    "fit_diff": 12.15,
                    "avg": 99.2,
                    "avg_dx": 1500.0,
                    "std_dev": 1.6,
                    "dist": [10, 5, 5, 5, 5, 10, 10, 20, 30, 50, 100, 150, 200, 400],
                    "fc_dist": [200, 200, 300, 150, 150],
                },
                {},
            ],
            "10030": [
                {},
                {},
                {},
                {
                    "cnt": 500.0,
                    "diff": "13+",
                    "fit_diff": 13.42,
                    "avg": 99.8,
                    "avg_dx": 2000.0,
                    "std_dev": 1.1,
                    "dist": [0, 0, 0, 0, 0, 0, 0, 0, 10, 15, 25, 50, 150, 250],
                    "fc_dist": [100, 100, 150, 75, 75],
                },
                {},
            ],
        },
        "diff_data": {},
    }


def _sample_dxdata() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "tags": [
            {"id": 14, "group_id": 1, "localized_name": {"en": "Slides", "zh-Hans": "星星谱"}},
            {"id": 11, "group_id": 3, "localized_name": {"en": "Easy", "zh-Hans": "水"}},
            {"id": 8, "group_id": 1, "localized_name": {"en": "Trills", "zh-Hans": "交互"}},
        ],
        "songs": [
            {
                "id": "dsng_8",
                "title": "True Love Song",
                "sheets": [
                    {
                        "id": "dsht_8_mas",
                        "type": "std",
                        "difficulty": "master",
                        "internalId": 8,
                    },
                    {
                        "id": "dsht_8_utage",
                        "type": "utage",
                        "difficulty": "utage",
                        "internalId": 100001,
                    },
                ],
            },
            {
                "id": "dsng_10030",
                "title": "ネコ日和。",
                "sheets": [
                    {
                        "id": "dsht_10030_mas",
                        "type": "dx",
                        "difficulty": "master",
                        "internalId": 10030,
                    }
                ],
            },
            # Missing internalId -> should fall back to normalized title match in merger
            {
                "id": "dsng_10008",
                "title": "ｔｒｕｅ  LOVE  song",
                "sheets": [
                    {
                        "id": "dsht_10008_mas",
                        "type": "dx",
                        "difficulty": "master",
                    }
                ],
            },
        ],
        "tagSongs": [
            {
                "song_id": "dsng_8",
                "sheet_id": "dsht_8_mas",
                "sheet_type": "std",
                "sheet_difficulty": "master",
                "tag_id": 8,
            },
            {
                "song_id": "dsng_10030",
                "sheet_id": "dsht_10030_mas",
                "sheet_type": "dx",
                "sheet_difficulty": "master",
                "tag_id": 14,
            },
            {
                "song_id": "dsng_10030",
                "sheet_id": "dsht_10030_mas",
                "sheet_type": "dx",
                "sheet_difficulty": "master",
                "tag_id": 11,
            },
            {
                "song_id": "dsng_10008",
                "sheet_id": "dsht_10008_mas",
                "sheet_type": "dx",
                "sheet_difficulty": "master",
                "tag_id": 11,
            },
            # Utage tag must be ignored
            {
                "song_id": "dsng_8",
                "sheet_id": "dsht_8_utage",
                "sheet_type": "utage",
                "sheet_difficulty": "utage",
                "tag_id": 14,
            },
        ],
        "aliases": [
            {"song_id": "dsng_10030", "name": "猫日和"},
            {"song_id": "dsng_10030", "name": "nekobiyori"},
            {"song_id": "dsng_10030", "name": "猫日和"},  # duplicate
        ],
    }


# ---------------------------------------------------------------------------
# DivingFishAdapter tests
# ---------------------------------------------------------------------------


@respx.mock
async def test_diving_fish_catalog_notes_utage_and_etag() -> None:
    route = respx.get(f"{DF_BASE_URL}/music_data").mock(
        side_effect=[
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"v1"'}),
            httpx.Response(304),
        ]
    )

    adapter = DivingFishAdapter()
    result = await adapter.fetch_catalog()
    assert result is not None
    charts, etag = result
    assert etag == '"v1"'
    # 3 normal songs * 4 diffs = 12; 2 utage songs skipped
    assert len(charts) == 12
    assert adapter.last_skipped_utage_count == 2
    assert all(c.genre != "宴会場" for c in charts)
    assert all(not c.chart_uid.startswith(("100001:", "99999:")) for c in charts)

    by_uid = {c.chart_uid: c for c in charts}
    sd_mas = by_uid["8:sd:3"]
    assert sd_mas.notes.to_list() == [263, 14, 19, 0, 6]
    assert sd_mas.notes.touch == 0
    assert sd_mas.bpm == 150.0
    assert sd_mas.source_ids == {"diving_fish": "8", "diving_fish_cid": "4"}

    dx_mas = by_uid["10030:dx:3"]
    assert dx_mas.notes.to_list() == [417, 8, 91, 41, 74]
    assert dx_mas.is_new is True

    # Duplicate title kept separate via song id; zero bpm becomes None
    dup_mas = by_uid["10008:dx:3"]
    assert dup_mas.title == sd_mas.title
    assert dup_mas.bpm is None

    # Second call with If-None-Match receives 304 -> None
    cached = await adapter.fetch_catalog(etag='"v1"')
    assert cached is None
    assert route.calls[1].request.headers["If-None-Match"] == '"v1"'


@respx.mock
async def test_diving_fish_stats_dist_indices_and_empty_slots() -> None:
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        side_effect=[
            httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"s1"'}),
            httpx.Response(304),
        ]
    )

    adapter = DivingFishAdapter()
    result = await adapter.fetch_stats()
    assert result is not None
    stats, etag = result
    assert etag == '"s1"'
    assert len(stats) == 2

    by_id = {s.source_song_id: s for s in stats}
    s8 = by_id["8"]
    assert s8.level_index == 3
    assert s8.fit_diff == pytest.approx(12.15)
    assert s8.cnt == 1000
    assert s8.sss_rate == pytest.approx((200 + 400) / 1000)
    assert s8.sssp_rate == pytest.approx(400 / 1000)

    s10030 = by_id["10030"]
    assert s10030.sss_rate == pytest.approx((150 + 250) / 500)
    assert s10030.sssp_rate == pytest.approx(250 / 500)

    assert await adapter.fetch_stats(etag='"s1"') is None


@respx.mock
async def test_diving_fish_public_b50_and_official_rating() -> None:
    route = respx.post(f"{DF_BASE_URL}/query/player").mock(
        return_value=httpx.Response(
            200,
            json={
                "username": "alice",
                "nickname": "Alice",
                "rating": 9999,
                "charts": {
                    "sd": [
                        {
                            "song_id": 8,
                            "type": "SD",
                            "level_index": 3,
                            "ds": 12.4,
                            "achievements": 100.5123,
                            "dxScore": 1500,
                            "fc": "fc",
                            "fs": "fs",
                            "ra": 1,  # intentionally bogus; must recompute from ds
                        }
                    ],
                    "dx": [
                        {
                            "song_id": 10030,
                            "type": "DX",
                            "level_index": 3,
                            "ds": 13.7,
                            "achievements": 100.25,
                            "dxScore": 2100,
                            "fc": "",
                            "fs": "",
                            "ra": 1,
                        }
                    ],
                },
            },
        )
    )

    adapter = DivingFishAdapter()
    snapshot = await adapter.fetch_peer_bests("alice")
    req_body = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert req_body == {"username": "alice", "b50": True}

    assert snapshot.account_key == "diving_fish:alice"
    assert snapshot.is_full_records is False
    expected_b35 = calc_chart_rating(12.4, 100.5123)
    expected_b15 = calc_chart_rating(13.7, 100.25)
    assert snapshot.b35_rating == expected_b35
    assert snapshot.b15_rating == expected_b15
    assert snapshot.total_rating == expected_b35 + expected_b15
    assert snapshot.b35_uids == ["8:sd:3"]
    assert snapshot.b15_uids == ["10030:dx:3"]


@respx.mock
async def test_diving_fish_full_records_with_import_token() -> None:
    route = respx.get(f"{DF_BASE_URL}/player/records").mock(
        return_value=httpx.Response(
            200,
            json={
                "username": "bob",
                "nickname": "Bob",
                "records": [
                    {
                        "song_id": 8,
                        "type": "SD",
                        "level_index": 3,
                        "ds": 12.4,
                        "achievements": 99.1,
                        "dxScore": 1400,
                    },
                    {
                        "song_id": 8,
                        "type": "SD",
                        "level_index": 3,
                        "ds": 12.4,
                        "achievements": 100.6,
                        "dxScore": 1550,
                        "fc": "ap",
                    },
                    {
                        "song_id": 10030,
                        "type": "DX",
                        "level_index": 3,
                        "ds": 13.7,
                        "achievements": 100.5,
                        "dxScore": 2200,
                    },
                    {
                        "song_id": 100001,  # utage must be excluded
                        "type": "DX",
                        "level_index": 0,
                        "ds": 13.5,
                        "achievements": 101.0,
                        "dxScore": 3000,
                    },
                ],
            },
        )
    )

    catalog, _ = DivingFishAdapter().parse_catalog(_sample_music_data())
    adapter = DivingFishAdapter(username="bob", import_token="secret-tok")
    snapshot = await adapter.fetch_player_snapshot(
        charts_by_source_id=build_source_id_index(catalog)
    )

    assert route.calls[0].request.headers["Import-Token"] == "secret-tok"
    assert snapshot.is_full_records is True
    assert len(snapshot.scores) == 2
    by_uid = {s.chart_uid: s for s in snapshot.scores}
    assert by_uid["8:sd:3"].achievement == pytest.approx(100.6)
    assert by_uid["8:sd:3"].official_rating == calc_chart_rating(12.4, 100.6)
    assert by_uid["8:sd:3"].is_b15 is False
    assert by_uid["10030:dx:3"].is_b15 is True
    assert by_uid["10030:dx:3"].in_b50 is True


@respx.mock
async def test_diving_fish_privacy_error() -> None:
    respx.post(f"{DF_BASE_URL}/query/player").mock(
        return_value=httpx.Response(403, json={"message": "user has disabled query"})
    )
    adapter = DivingFishAdapter()
    with pytest.raises(DivingFishError, match="disabled query"):
        await adapter.fetch_peer_bests("private_user")


# ---------------------------------------------------------------------------
# DXRatingAdapter tests
# ---------------------------------------------------------------------------


@respx.mock
async def test_dxrating_internal_id_join_tags_aliases_and_304() -> None:
    route = respx.get(DEFAULT_DXDATA_URL).mock(
        side_effect=[
            httpx.Response(200, json=_sample_dxdata(), headers={"ETag": '"dx1"'}),
            httpx.Response(304),
        ]
    )

    adapter = DXRatingAdapter()
    result = await adapter.fetch_tags()
    assert result is not None
    payloads, etag = result
    assert etag == '"dx1"'
    # 3 non-utage sheets with tags/aliases; utage sheet skipped
    assert len(payloads) == 3

    by_id = {p.source_song_id: p for p in payloads if p.source_song_id is not None}
    assert by_id["8"].chart_type == "sd"
    assert by_id["8"].level_index == 3
    assert by_id["8"].tags == ["交互"]

    assert by_id["10030"].chart_type == "dx"
    assert by_id["10030"].level_index == 3
    assert by_id["10030"].tags == ["星星谱", "水"]
    assert by_id["10030"].aliases == ["猫日和", "nekobiyori"]

    missing_id_payload = [p for p in payloads if p.source_song_id is None][0]
    assert missing_id_payload.tags == ["水"]
    assert normalize_title(missing_id_payload.title) == "true love song"

    assert await adapter.fetch_tags(etag='"dx1"') is None
    assert route.calls[1].request.headers["If-None-Match"] == '"dx1"'


# ---------------------------------------------------------------------------
# LxnsAdapter tests
# ---------------------------------------------------------------------------


@respx.mock
async def test_lxns_catalog_bests_scores_and_headers() -> None:
    catalog, _ = DivingFishAdapter().parse_catalog(_sample_music_data())
    source_idx = build_source_id_index(catalog)

    song_list_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/song/list?notes=true").mock(
        return_value=httpx.Response(
            200,
            json={
                "songs": [
                    {
                        "id": 8,
                        "title": "True Love Song",
                        "artist": "Kai",
                        "genre": "舞萌",
                        "bpm": 150,
                        "difficulties": {
                            "standard": [
                                {
                                    "level_index": 3,
                                    "level": "12",
                                    "level_value": 12.4,
                                    "note_designer": "ニャイン",
                                    "notes": {
                                        "tap": 263,
                                        "hold": 14,
                                        "slide": 19,
                                        "touch": 0,
                                        "break": 6,
                                    },
                                }
                            ]
                        },
                    }
                ]
            },
        )
    )
    bests_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123456/bests").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "code": 200,
                "data": {
                    "standard": [
                        {
                            "id": 8,
                            "song_name": "True Love Song",
                            "type": "standard",
                            "level_index": 3,
                            "achievements": 100.5,
                            "dx_score": 1550,
                            "level_value": 12.4,
                        }
                    ],
                    "dx": [
                        {
                            # Base ID 30 maps via +10000 offset to DF DX chart 10030:dx:3
                            "id": 30,
                            "song_name": "ネコ日和。",
                            "type": "dx",
                            "level_index": 3,
                            "achievements": 100.2,
                            "dx_score": 2100,
                            "level_value": 13.7,
                        }
                    ],
                },
            },
        )
    )
    scores_route = respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/123456/scores").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "code": 200,
                "data": [
                    {
                        "id": 8,
                        "song_name": "True Love Song",
                        "type": "standard",
                        "level_index": 3,
                        "achievements": 100.5,
                        "dx_score": 1550,
                        "level_value": 12.4,
                    },
                    {
                        "id": 30,
                        "song_name": "ネコ日和。",
                        "type": "dx",
                        "level_index": 2,
                        "achievements": 98.4,
                        "dx_score": 1200,
                        "level_value": 9.5,
                    },
                ],
            },
        )
    )

    adapter = LxnsAdapter(
        friend_code="123456",
        api_token="lxns-user-tok",
        token_header="X-User-Token",
    )
    cat_res = await adapter.fetch_catalog()
    assert cat_res is not None
    lxns_charts, _ = cat_res
    assert len(lxns_charts) == 1
    assert lxns_charts[0].notes.to_list() == [263, 14, 19, 0, 6]
    assert song_list_route.calls[0].request.headers["X-User-Token"] == "lxns-user-tok"

    snapshot = await adapter.fetch_player_snapshot(charts_by_source_id=source_idx)
    assert bests_route.calls[0].request.headers["X-User-Token"] == "lxns-user-tok"
    assert scores_route.calls[0].request.headers["X-User-Token"] == "lxns-user-tok"
    assert snapshot.account_key == "lxns:123456"
    assert snapshot.is_full_records is True
    by_uid = {s.chart_uid: s for s in snapshot.scores}
    assert set(by_uid.keys()) == {"8:sd:3", "10030:dx:3", "10030:dx:2"}
    assert by_uid["10030:dx:3"].official_rating == calc_chart_rating(13.7, 100.2)
    assert by_uid["10030:dx:3"].in_b50 is True
    assert by_uid["10030:dx:3"].is_b15 is True
    assert by_uid["10030:dx:2"].in_b50 is False

    # Peer bests uses Authorization header when configured and skips /scores
    peer_adapter = LxnsAdapter(api_token="dev-tok")
    peer = await peer_adapter.fetch_peer_bests("123456", charts_by_source_id=source_idx)
    assert bests_route.calls[1].request.headers["Authorization"] == "dev-tok"
    assert peer.is_full_records is False
    assert len(peer.scores) == 2


@respx.mock
async def test_lxns_scores_403_falls_back_to_bests() -> None:
    respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/555/bests").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "standard": [
                        {
                            "id": 8,
                            "type": "standard",
                            "level_index": 3,
                            "achievements": 100.0,
                            "level_value": 12.4,
                        }
                    ],
                    "dx": [],
                }
            },
        )
    )
    respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/555/scores").mock(
        return_value=httpx.Response(403, json={"message": "forbidden"})
    )

    adapter = LxnsAdapter(friend_code="555", api_token="limited-tok")
    snapshot = await adapter.fetch_player_snapshot()
    assert snapshot.is_full_records is False
    assert len(snapshot.scores) == 1

    respx.get(f"{DEFAULT_LXNS_BASE_URL}/player/999/bests").mock(
        return_value=httpx.Response(404, json={"message": "not found"})
    )
    with pytest.raises(LxnsError, match="999"):
        await adapter.fetch_peer_bests("999")


# ---------------------------------------------------------------------------
# ArcadeQrAdapter tests
# ---------------------------------------------------------------------------


def test_arcade_qr_extract_and_persistence(tmp_path: Path) -> None:
    raw = "SGWCMAID2401011234567890ABCDEF"
    assert extract_sgwcmaid_code(raw) == raw
    assert extract_sgwcmaid_code(f"prefix {raw} suffix") == raw

    with pytest.raises(ArcadeQrError):
        extract_sgwcmaid_code("not-a-qr-code!!!")

    creds_file = tmp_path / "arcade_creds.json"
    with SQLiteStore(":memory:") as store:
        adapter = ArcadeQrAdapter(store=store, credentials_path=creds_file)
        adapter.save_credentials("player1", b"encrypted-blob-123")
        assert adapter.load_credentials("arcade_qr:player1") == b"encrypted-blob-123"
        assert creds_file.is_file()
        if os.name == "posix":
            mode = stat.S_IMODE(creds_file.stat().st_mode)
            assert mode == 0o600
        assert adapter.clear_credentials("player1") is True
        assert adapter.load_credentials("player1") is None


async def test_arcade_qr_missing_maimai_py_raises_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> Any:
        if name.startswith("maimai_py"):
            raise ImportError("No module named 'maimai_py'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)

    adapter = ArcadeQrAdapter()
    with pytest.raises(ArcadeDependencyError, match="maimai-py"):
        await adapter.fetch_player_snapshot(qr_payload="SGWCMAID000111222333")


async def test_arcade_qr_mocked_maimai_py_flow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_scores = [
        types.SimpleNamespace(
            id=8,
            type=types.SimpleNamespace(value="standard"),
            level_index=types.SimpleNamespace(value=3),
            achievements=100.5,
            dx_score=1540,
            fc=types.SimpleNamespace(name="FC"),
            fs=None,
            level_value=12.4,
        ),
        types.SimpleNamespace(
            id=10030,
            type=types.SimpleNamespace(value="dx"),
            level_index=types.SimpleNamespace(value=3),
            achievements=100.1,
            dx_score=2050,
            fc=None,
            fs=None,
            level_value=13.7,
        ),
        types.SimpleNamespace(
            id=100001,  # utage skipped
            type=types.SimpleNamespace(value="dx"),
            level_index=0,
            achievements=101.0,
            dx_score=3000,
            fc=None,
            fs=None,
            level_value=13.5,
        ),
    ]

    class FakeIdentifier:
        def __init__(self, credentials: bytes) -> None:
            self.credentials = credentials

    class FakeClient:
        async def identifiers(self, code: str, *, provider: Any) -> FakeIdentifier:
            assert code == "SGWCMAIDTEST999"
            return FakeIdentifier(credentials=b"aes-enc-cred")

        async def scores(self, identifier: FakeIdentifier, *, provider: Any) -> Any:
            assert identifier.credentials == b"aes-enc-cred"
            return types.SimpleNamespace(scores=fake_scores)

    class FakeArcadeProvider:
        pass

    fake_maimai = types.ModuleType("maimai_py")
    fake_maimai.MaimaiClient = FakeClient  # type: ignore[attr-defined]
    fake_maimai.PlayerIdentifier = FakeIdentifier  # type: ignore[attr-defined]
    fake_providers = types.ModuleType("maimai_py.providers")
    fake_providers.ArcadeProvider = FakeArcadeProvider  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "maimai_py", fake_maimai)
    monkeypatch.setitem(sys.modules, "maimai_py.providers", fake_providers)

    catalog, _ = DivingFishAdapter().parse_catalog(_sample_music_data())
    source_idx = build_source_id_index(catalog)

    with SQLiteStore(tmp_path / "arcade.db") as store:
        adapter = ArcadeQrAdapter(store=store)
        snap1 = await adapter.fetch_player_snapshot(
            account="me",
            qr_payload="SGWCMAIDTEST999",
            charts_by_source_id=source_idx,
        )
        assert snap1.account_key == "arcade_qr:me"
        assert snap1.source == "arcade_qr"
        assert len(snap1.scores) == 2
        assert adapter.load_credentials("me") == b"aes-enc-cred"

        # Reuse saved credentials without rescanning
        snap2 = await adapter.fetch_player_snapshot(
            account="me",
            charts_by_source_id=source_idx,
        )
        assert snap2.total_rating == calc_chart_rating(12.4, 100.5) + calc_chart_rating(13.7, 100.1)

        with pytest.raises(NotImplementedError):
            await adapter.fetch_peer_bests("me")


def test_arcade_qr_base64_missing_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> Any:
        if name in ("cv2", "pyzbar.pyzbar", "PIL.Image"):
            raise ImportError(f"blocked {name}")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
    with pytest.raises(ArcadeDependencyError, match="uv sync --extra qr"):
        extract_sgwcmaid_code(f"data:image/png;base64,{b64}")


# ---------------------------------------------------------------------------
# CatalogMerger tests
# ---------------------------------------------------------------------------


@respx.mock
async def test_catalog_merger_full_sync_ttl_and_304() -> None:
    cat_route = respx.get(f"{DF_BASE_URL}/music_data").mock(
        side_effect=[
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v1"'}),
            httpx.Response(304),
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v2"'}),
        ]
    )
    stats_route = respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        side_effect=[
            httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"st-v1"'}),
            httpx.Response(304),
            httpx.Response(304),
        ]
    )
    tags_route = respx.get(DEFAULT_DXDATA_URL).mock(
        side_effect=[
            httpx.Response(200, json=_sample_dxdata(), headers={"ETag": '"dx-v1"'}),
            httpx.Response(304),
            httpx.Response(304),
        ]
    )

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(
            store,
            DivingFishAdapter(),
            DXRatingAdapter(),
        )

        # 1. Initial sync merges catalog + stats + tags
        r1 = await merger.sync()
        assert r1.catalog_status == "updated"
        assert r1.stats_status == "updated"
        assert r1.tags_status == "updated"
        assert r1.total_charts == 12
        assert r1.skipped_utage_count == 2
        assert r1.stats_matched_charts == 2
        assert r1.tags_matched_charts == 3
        assert r1.aliases_matched_charts == 1
        assert r1.tag_match_rate == pytest.approx(3 / 12, abs=1e-4)

        dx_mas = store.get_chart("10030:dx:3")
        assert dx_mas is not None
        assert dx_mas.fit_diff == pytest.approx(13.42)
        assert dx_mas.tags == ["星星谱", "水"]
        assert dx_mas.aliases == ["猫日和", "nekobiyori"]

        # Fallback title join worked for 10008:dx:3
        dup_mas = store.get_chart("10008:dx:3")
        assert dup_mas is not None
        assert dup_mas.tags == ["水"]

        # 2. Immediate second sync hits TTL cache (zero additional HTTP requests)
        r2 = await merger.sync()
        assert r2.catalog_status == "cached_fresh"
        assert r2.stats_status == "cached_fresh"
        assert r2.tags_status == "cached_fresh"
        assert r2.total_charts == 12
        assert len(cat_route.calls) == 1
        assert len(stats_route.calls) == 1
        assert len(tags_route.calls) == 1

        # 3. Expire TTLs -> sends If-None-Match ETags -> HTTP 304 preserves everything
        for key, etag in (
            (CACHE_KEY_DF_CATALOG, '"cat-v1"'),
            (CACHE_KEY_DF_STATS, '"st-v1"'),
            (CACHE_KEY_DXRATING_TAGS, '"dx-v1"'),
        ):
            store.set_cache_meta(key, etag=etag, ttl_sec=0, updated_at=0.0)

        r3 = await merger.sync()
        assert r3.catalog_status == "not_modified"
        assert r3.stats_status == "not_modified"
        assert r3.tags_status == "not_modified"
        assert cat_route.calls[1].request.headers["If-None-Match"] == '"cat-v1"'
        assert stats_route.calls[1].request.headers["If-None-Match"] == '"st-v1"'
        assert tags_route.calls[1].request.headers["If-None-Match"] == '"dx-v1"'

        # 4. Catalog updates while stats & tags return 304 -> prior stats & tags preserved!
        for key, etag in (
            (CACHE_KEY_DF_CATALOG, '"cat-v1"'),
            (CACHE_KEY_DF_STATS, '"st-v1"'),
            (CACHE_KEY_DXRATING_TAGS, '"dx-v1"'),
        ):
            store.set_cache_meta(key, etag=etag, ttl_sec=0, updated_at=0.0)

        r4 = await merger.sync()
        assert r4.catalog_status == "updated"
        assert r4.stats_status == "not_modified"
        assert r4.tags_status == "not_modified"
        dx_mas_after = store.get_chart("10030:dx:3")
        assert dx_mas_after is not None
        assert dx_mas_after.fit_diff == pytest.approx(13.42)
        assert dx_mas_after.tags == ["星星谱", "水"]
        assert dx_mas_after.aliases == ["猫日和", "nekobiyori"]


@respx.mock
async def test_catalog_merger_empty_db_304_refetches() -> None:
    cat_route = respx.get(f"{DF_BASE_URL}/music_data").mock(
        side_effect=[
            httpx.Response(304),
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"fresh"'}),
        ]
    )
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        return_value=httpx.Response(200, json=_sample_chart_stats())
    )

    with SQLiteStore(":memory:") as store:
        store.set_cache_meta(CACHE_KEY_DF_CATALOG, etag='"stale"', ttl_sec=0, updated_at=0.0)
        merger = CatalogMerger(store, DivingFishAdapter(), dxrating=None)
        result = await merger.sync()
        assert result.catalog_status == "updated"
        assert result.tags_status == "skipped"
        assert result.total_charts == 12
        assert len(cat_route.calls) == 2
        assert "If-None-Match" not in cat_route.calls[1].request.headers


@respx.mock
async def test_catalog_merger_dxrating_timeout_preserves_existing_tags() -> None:
    respx.get(f"{DF_BASE_URL}/music_data").mock(
        side_effect=[
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v1"'}),
            httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v2"'}),
        ]
    )
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        side_effect=[
            httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"st-v1"'}),
            httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"st-v2"'}),
        ]
    )
    respx.get(DEFAULT_DXDATA_URL).mock(
        side_effect=[
            httpx.Response(200, json=_sample_dxdata(), headers={"ETag": '"dx-v1"'}),
            httpx.ReadTimeout("dxrating timed out"),
        ]
    )

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(store, DivingFishAdapter(), DXRatingAdapter())
        r1 = await merger.sync()
        assert r1.tags_status == "updated"
        assert r1.tags_warning is None
        assert r1.tags_matched_charts == 3

        # Expire all caches and fail DXRating with timeout
        for key in (CACHE_KEY_DF_CATALOG, CACHE_KEY_DF_STATS, CACHE_KEY_DXRATING_TAGS):
            store.set_cache_meta(key, etag='"old"', ttl_sec=0, updated_at=0.0)

        r2 = await merger.sync()
        assert r2.catalog_status == "updated"
        assert r2.stats_status == "updated"
        assert r2.tags_status == "failed_fallback"
        assert r2.tags_warning is not None
        assert "OVERSEAS_PROXY" in r2.tags_warning
        assert "DXRATING_DATA_URL" in r2.tags_warning
        assert r2.total_charts == 12
        assert r2.stats_matched_charts == 2
        assert r2.tags_matched_charts == 3

        # Existing tags & aliases preserved, and cache_meta remains expired for retry
        dx_mas = store.get_chart("10030:dx:3")
        assert dx_mas is not None
        assert dx_mas.tags == ["星星谱", "水"]
        assert dx_mas.aliases == ["猫日和", "nekobiyori"]
        assert store.is_cache_fresh(CACHE_KEY_DXRATING_TAGS) is False


@respx.mock
async def test_catalog_merger_dxrating_502_on_initial_sync_does_not_abort() -> None:
    respx.get(f"{DF_BASE_URL}/music_data").mock(
        return_value=httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v1"'})
    )
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        return_value=httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"st-v1"'})
    )
    respx.get(DEFAULT_DXDATA_URL).mock(
        return_value=httpx.Response(502, text="bad gateway")
    )

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(store, DivingFishAdapter(), DXRatingAdapter())
        result = await merger.sync()

        assert result.catalog_status == "updated"
        assert result.stats_status == "updated"
        assert result.tags_status == "failed_fallback"
        assert result.total_charts == 12
        assert result.stats_matched_charts == 2
        assert result.tags_matched_charts == 0
        assert result.tags_warning is not None
        assert "502" in result.tags_warning
        assert "OVERSEAS_PROXY" in result.tags_warning
        assert "DXRATING_DATA_URL" in result.tags_warning
        assert store.get_chart("10030:dx:3") is not None
        assert store.get_cache_meta(CACHE_KEY_DXRATING_TAGS) is None


async def test_catalog_merger_concurrent_dist_lxns_aliases_and_removed_charts() -> None:
    import asyncio

    from maimai_recommender_mcp.data.merger import CACHE_KEY_LXNS_ALIASES

    both_entered = asyncio.Event()
    entered_count = 0

    async def barrier() -> None:
        nonlocal entered_count
        entered_count += 1
        if entered_count >= 2:
            both_entered.set()
        await asyncio.wait_for(both_entered.wait(), timeout=2.0)

    class ConcurrentDF(DivingFishAdapter):
        def __init__(self, songs_seq: list[list[dict[str, Any]]]) -> None:
            super().__init__()
            self._songs_seq = songs_seq
            self._call = 0

        async def fetch_catalog(self, *, etag: str | None = None, include_utage: bool = False) -> Any:
            if self._call == 0:
                await barrier()
            songs = self._songs_seq[self._call]
            self._call += 1
            charts, _ = self.parse_catalog(songs, include_utage=include_utage)
            return charts, f'"cat-{self._call}"'

        async def fetch_stats(self, *, etag: str | None = None) -> Any:
            if etag is None:
                await barrier()
                return self.parse_stats(_sample_chart_stats()), '"st-1"'
            return None

    class StubDX(DXRatingAdapter):
        async def fetch_tags(self, *, etag: str | None = None) -> Any:
            if etag is None:
                return self.parse_dxdata(_sample_dxdata()), '"dx-1"'
            return None

    class StubLXNS(LxnsAdapter):
        async def fetch_aliases(self, *, etag: str | None = None) -> Any:
            if etag is None:
                return {"8": ["真爱歌"], "30": ["猫日和", "白日猫"]}, '"al-1"'
            return None

    full_songs = _sample_music_data()
    trimmed_songs = [s for s in full_songs if s["id"] != "10008"]

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(
            store,
            ConcurrentDF([full_songs, trimmed_songs]),
            StubDX(),
            lxns=StubLXNS(),
            enable_lxns_aliases=True,
        )

        r1 = await merger.sync()
        assert r1.catalog_status == "updated"
        assert r1.stats_status == "updated"
        assert r1.tags_status == "updated"
        assert r1.aliases_status == "updated"
        assert r1.removed_charts_count == 0
        assert entered_count >= 2  # proves true concurrency via asyncio.gather

        c8 = store.get_chart("8:sd:3")
        assert c8 is not None
        assert "真爱歌" in c8.aliases
        assert c8.dist is not None and len(c8.dist) == 14

        c10030 = store.get_chart("10030:dx:3")
        assert c10030 is not None
        assert c10030.aliases == ["猫日和", "nekobiyori", "白日猫"]
        assert c10030.dist is not None and len(c10030.dist) == 14

        # Second sync drops song 10008 (4 diffs) while stats/tags/aliases hit 304 -> dist & aliases preserved!
        for key, etag in (
            (CACHE_KEY_DF_CATALOG, '"cat-1"'),
            (CACHE_KEY_DF_STATS, '"st-1"'),
            (CACHE_KEY_DXRATING_TAGS, '"dx-1"'),
            (CACHE_KEY_LXNS_ALIASES, '"al-1"'),
        ):
            store.set_cache_meta(key, etag=etag, ttl_sec=0, updated_at=0.0)

        r2 = await merger.sync()
        assert r2.catalog_status == "updated"
        assert r2.stats_status == "not_modified"
        assert r2.tags_status == "not_modified"
        assert r2.aliases_status == "not_modified"
        assert r2.removed_charts_count == 4
        assert r2.total_charts == 8
        assert len(store.get_charts()) == 8
        assert len(store.get_charts(include_removed=True)) == 12
        removed = store.get_chart("10008:dx:3")
        assert removed is not None and removed.is_removed is True
        c10030_after = store.get_chart("10030:dx:3")
        assert c10030_after is not None
        assert c10030_after.dist is not None and len(c10030_after.dist) == 14
        assert "白日猫" in c10030_after.aliases


@respx.mock
async def test_catalog_merger_lxns_aliases_failure_degrades_gracefully() -> None:
    respx.get(f"{DF_BASE_URL}/music_data").mock(
        return_value=httpx.Response(200, json=_sample_music_data(), headers={"ETag": '"cat-v1"'})
    )
    respx.get(f"{DF_BASE_URL}/chart_stats").mock(
        return_value=httpx.Response(200, json=_sample_chart_stats(), headers={"ETag": '"st-v1"'})
    )
    respx.get(DEFAULT_DXDATA_URL).mock(
        return_value=httpx.Response(200, json=_sample_dxdata(), headers={"ETag": '"dx-v1"'})
    )
    respx.get(f"{DEFAULT_LXNS_BASE_URL}/alias/list").mock(
        return_value=httpx.Response(502, text="bad gateway")
    )

    with SQLiteStore(":memory:") as store:
        merger = CatalogMerger(
            store,
            DivingFishAdapter(),
            DXRatingAdapter(),
            lxns=LxnsAdapter(),
            enable_lxns_aliases=True,
        )
        result = await merger.sync()
        assert result.catalog_status == "updated"
        assert result.stats_status == "updated"
        assert result.tags_status == "updated"
        assert result.aliases_status == "failed_fallback"
        assert result.aliases_warning is not None
        assert "LXNS" in result.aliases_warning


def test_build_source_id_index_all_keys_and_utage_flag() -> None:
    chart = CanonicalChart(
        chart_uid="8:sd:3",
        title="True Love Song",
        chart_type="sd",
        level_index=3,
        ds=12.4,
        notes=ChartNotes(tap=200, hold=10, slide=10, break_=5),
        source_ids={"diving_fish": "8", "lxns": "8", "future_v2": "fv2-88"},
    )
    idx = build_source_id_index([chart])
    assert len(idx["8"]) == 1  # deduplicated
    assert idx["fv2-88"] == [chart]

    charts_with_utage, skipped = DivingFishAdapter().parse_catalog(
        _sample_music_data(), include_utage=True
    )
    assert skipped == 0
    by_uid = {c.chart_uid: c for c in charts_with_utage}
    assert by_uid["100001:dx:0"].is_utage is True
    assert by_uid["99999:dx:0"].is_utage is True
    assert by_uid["8:sd:3"].is_utage is False


# ---------------------------------------------------------------------------
# R-14 / R-16 Arcade QR safety & Settings tests
# ---------------------------------------------------------------------------


def test_arcade_qr_blocks_local_paths_and_enforces_size_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maimai_recommender_mcp.config import Settings

    # 1. Settings defaults for local file access
    s_stdio = Settings(_env_file=None, mcp_transport="stdio", qr_allow_local_file=None)
    assert s_stdio.effective_qr_allow_local_file is True
    s_http = Settings(_env_file=None, mcp_transport="streamable-http", qr_allow_local_file=None)
    assert s_http.effective_qr_allow_local_file is False
    s_override = Settings(_env_file=None, mcp_transport="streamable-http", qr_allow_local_file=True)
    assert s_override.effective_qr_allow_local_file is True
    s_font = Settings(_env_file=None, radar_font_path="  ", qr_max_image_bytes="")  # type: ignore[arg-type]
    assert s_font.radar_font_path is None
    assert s_font.qr_max_image_bytes == 5 * 1024 * 1024

    # 2. allow_local_file=False must reject local paths WITHOUT probing Path.is_file()
    def fail_is_file(self: Path) -> bool:
        raise AssertionError(f"Path.is_file() must not be called when allow_local_file=False: {self}")

    monkeypatch.setattr(Path, "is_file", fail_is_file)
    for bad_path in ("/etc/passwd", "~/secret.png", "./qr.png", "../qr.png", "C:\\temp\\qr.png"):
        with pytest.raises(ArcadeQrError, match="disabled"):
            extract_sgwcmaid_code(bad_path, allow_local_file=False)

    # Raw SGWCMAID code still works with allow_local_file=False
    assert extract_sgwcmaid_code("SGWCMAIDSAFE1234", allow_local_file=False) == "SGWCMAIDSAFE1234"

    # 3. Oversized base64 rejected BEFORE b64decode
    oversized_b64 = base64.b64encode(b"x" * 2048).decode("ascii")
    with pytest.raises(ArcadeQrError, match="maximum allowed size"):
        extract_sgwcmaid_code(f"data:image/png;base64,{oversized_b64}", max_image_bytes=1024)

    # 4. Oversized local file rejected when allow_local_file=True
    monkeypatch.undo()
    big_file = tmp_path / "big.png"
    big_file.write_bytes(b"y" * 2048)
    with pytest.raises(ArcadeQrError, match="maximum allowed size"):
        extract_sgwcmaid_code(str(big_file), allow_local_file=True, max_image_bytes=1024)


async def test_arcade_qr_closes_client_and_clears_expired_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    events: list[str] = []

    class InvalidCredentialError(RuntimeError):
        pass

    class FakeIdentifier:
        def __init__(self, credentials: bytes) -> None:
            self.credentials = credentials

    class FailingClient:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def __aenter__(self) -> FailingClient:
            events.append("enter")
            return self

        async def __aexit__(self, *args: Any) -> None:
            events.append("exit")

        async def scores(self, identifier: FakeIdentifier, *, provider: Any) -> Any:
            events.append("scores")
            raise self._exc

    current_exc: list[Exception] = [InvalidCredentialError("credentials expired")]

    fake_maimai = types.ModuleType("maimai_py")
    fake_maimai.MaimaiClient = lambda: FailingClient(current_exc[0])  # type: ignore[attr-defined]
    fake_maimai.PlayerIdentifier = FakeIdentifier  # type: ignore[attr-defined]
    fake_providers = types.ModuleType("maimai_py.providers")
    fake_providers.ArcadeProvider = type("FakeArcadeProvider", (), {})  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "maimai_py", fake_maimai)
    monkeypatch.setitem(sys.modules, "maimai_py.providers", fake_providers)

    with SQLiteStore(tmp_path / "creds.db") as store:
        adapter = ArcadeQrAdapter(store=store)
        adapter.save_credentials("me", b"old-cred")

        # Network timeout must close client, wrap into ArcadeQrError, and NOT wipe saved credentials
        current_exc[0] = httpx.ReadTimeout("temporary timeout")
        with pytest.raises(ArcadeQrError, match="ARCADE_PROXY"):
            await adapter.fetch_player_snapshot(account="me")
        assert events == ["enter", "scores", "exit"]
        assert adapter.load_credentials("me") == b"old-cred"

        # Expired/invalid credentials must close client, clear credentials, and advise rescan
        events.clear()
        current_exc[0] = InvalidCredentialError("credentials expired")
        with pytest.raises(ArcadeQrError, match="rescan"):
            await adapter.fetch_player_snapshot(account="me")
        assert events == ["enter", "scores", "exit"]
        assert adapter.load_credentials("me") is None


async def test_arcade_qr_proxy_forwarding_fallback_and_error_wrapping(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import ssl

    provider_proxies: list[str | None] = []
    client_httpx_instances: list[httpx.AsyncClient] = []
    attempts: list[str | None] = []

    class ArcadeError(RuntimeError):
        pass

    class InvalidPlayerIdentifierError(RuntimeError):
        pass

    class FakeIdentifier:
        def __init__(self, credentials: bytes) -> None:
            self.credentials = credentials

    behavior: list[Exception | None] = [None]

    class SpyArcadeProvider:
        def __init__(self, http_proxy: str | None = None) -> None:
            self.http_proxy = http_proxy
            provider_proxies.append(http_proxy)

    class SpyClient:
        def __init__(self, httpx_client: httpx.AsyncClient | None = None) -> None:
            if httpx_client is not None:
                client_httpx_instances.append(httpx_client)

        async def identifiers(self, code: str, *, provider: SpyArcadeProvider) -> FakeIdentifier:
            attempts.append(provider.http_proxy)
            exc = behavior.pop(0) if behavior else None
            if exc is not None:
                raise exc
            return FakeIdentifier(credentials=b"new-cred")

        async def scores(self, identifier: FakeIdentifier, *, provider: SpyArcadeProvider) -> Any:
            return types.SimpleNamespace(scores=[])

    fake_maimai = types.ModuleType("maimai_py")
    fake_maimai.MaimaiClient = SpyClient  # type: ignore[attr-defined]
    fake_maimai.PlayerIdentifier = FakeIdentifier  # type: ignore[attr-defined]
    fake_providers = types.ModuleType("maimai_py.providers")
    fake_providers.ArcadeProvider = SpyArcadeProvider  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "maimai_py", fake_maimai)
    monkeypatch.setitem(sys.modules, "maimai_py.providers", fake_providers)

    ssl_ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)

    with SQLiteStore(tmp_path / "proxy_qr.db") as store:
        # 1. Explicit http_proxy forwarded to ArcadeProvider and injected httpx_client closed
        adapter = ArcadeQrAdapter(
            store=store,
            http_proxy="http://user:pw@127.0.0.1:9000",
            ssl_context=ssl_ctx,
        )
        behavior[:] = [None]
        await adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDPROXY123")
        assert provider_proxies == ["http://user:pw@127.0.0.1:9000"]
        assert len(client_httpx_instances) == 1
        assert client_httpx_instances[0].trust_env is False
        assert client_httpx_instances[0].is_closed is True

        # 2. Fallback proxy retries once on direct network/empty-body error
        provider_proxies.clear()
        attempts.clear()
        fb_adapter = ArcadeQrAdapter(
            store=store,
            http_proxy=None,
            fallback_proxy="http://fallback-user:fbsecret@127.0.0.1:7890",
            ssl_context=ssl_ctx,
        )
        behavior[:] = [ArcadeError("empty response from title server"), None]
        await fb_adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDRETRY123")
        assert attempts == [None, "http://fallback-user:fbsecret@127.0.0.1:7890"]

        # 3. Auth error must NOT retry via fallback_proxy and wraps into ArcadeQrError
        attempts.clear()
        behavior[:] = [InvalidPlayerIdentifierError("QR expired")]
        with pytest.raises(ArcadeQrError, match="InvalidPlayerIdentifierError"):
            await fb_adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDEXPIRED1")
        assert attempts == [None]

        # 4. Proxy failure wraps arbitrary exception and redacts proxy password
        behavior[:] = [RuntimeError("failed via http://user:pw@127.0.0.1:9000")]
        with pytest.raises(ArcadeQrError) as exc_info:
            await adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDFAIL1234")
        err_msg = str(exc_info.value)
        assert "RuntimeError" in err_msg
        assert "ARCADE_PROXY" in err_msg
        assert "pw@" not in err_msg
        assert "***@127.0.0.1:9000" in err_msg

        # 5. JSONDecodeError (empty body from cloud IP block) wraps into ArcadeQrError mentioning ARCADE_PROXY
        behavior[:] = [json.JSONDecodeError("Expecting value", "", 0)]
        with pytest.raises(ArcadeQrError, match="ARCADE_PROXY"):
            await adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDEMPTY123")


def test_service_resolves_arcade_proxy_modes(tmp_path: Path) -> None:
    from maimai_recommender_mcp.config import Settings
    from maimai_recommender_mcp.service import RecommenderService

    # Explicit ARCADE_PROXY overrides everything
    s_explicit = Settings(
        _env_file=None,
        data_dir=tmp_path / "s1",
        network_mode="auto",
        overseas_proxy="http://127.0.0.1:7890",
        arcade_proxy="socks5://127.0.0.1:1080",
    )
    svc1 = RecommenderService(settings=s_explicit)
    try:
        assert svc1.arcade_qr.http_proxy == "socks5://127.0.0.1:1080"
        assert svc1.arcade_qr.fallback_proxy is None
        assert svc1.arcade_qr.ssl_context is svc1.router.ssl_context
    finally:
        svc1.close()

    # proxy_all forwards resolved_proxy directly
    s_proxy_all = Settings(
        _env_file=None,
        data_dir=tmp_path / "s2",
        network_mode="proxy_all",
        overseas_proxy="http://127.0.0.1:7890",
    )
    svc2 = RecommenderService(settings=s_proxy_all)
    try:
        assert svc2.arcade_qr.http_proxy == "http://127.0.0.1:7890"
        assert svc2.arcade_qr.fallback_proxy is None
    finally:
        svc2.close()

    # auto mode uses resolved_proxy as fallback_proxy
    s_auto = Settings(
        _env_file=None,
        data_dir=tmp_path / "s3",
        network_mode="auto",
        overseas_proxy="http://127.0.0.1:7890",
    )
    svc3 = RecommenderService(settings=s_auto)
    try:
        assert svc3.arcade_qr.http_proxy is None
        assert svc3.arcade_qr.fallback_proxy == "http://127.0.0.1:7890"
    finally:
        svc3.close()

    # direct mode disables both primary and fallback proxies
    s_direct = Settings(
        _env_file=None,
        data_dir=tmp_path / "s4",
        network_mode="direct",
        overseas_proxy="http://127.0.0.1:7890",
    )
    svc4 = RecommenderService(settings=s_direct)
    try:
        assert svc4.arcade_qr.http_proxy is None
        assert svc4.arcade_qr.fallback_proxy is None
    finally:
        svc4.close()


def test_pyproject_qr_extra_and_resvg_py_installed() -> None:
    import tomllib

    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    deps = data["project"]["dependencies"]
    qr_extra = data["project"]["optional-dependencies"]["qr"]
    assert any(d.startswith("resvg-py") for d in deps)
    assert any(d.startswith("certifi") for d in deps)
    assert any(d.startswith("maimai-py") for d in qr_extra)
    assert any(d.startswith("opencv-python-headless") for d in qr_extra)

    resvg_py = importlib.import_module("resvg_py")
    assert resvg_py is not None


async def test_arcade_qr_block_keywords_single_use_retry_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from maimai_recommender_mcp.adapters.arcade_qr import _is_network_or_block_error
    from maimai_recommender_mcp.config import Settings
    from maimai_recommender_mcp.service import RecommenderService

    # 1. Words containing "ip" as a substring must NOT trigger block detection.
    for msg in (
        "invalid script error",
        "zip file corrupted",
        "skip missing field",
        "multiple items found",
        "description missing",
    ):
        assert _is_network_or_block_error(RuntimeError(msg)) is False
    for msg in ("cloud IP blocked", "empty response", "ArcadeError: bad"):
        assert _is_network_or_block_error(RuntimeError(msg)) is True

    # 2. Single-use QR code must NOT call identifiers(code) a second time when scores() retries via fallback_proxy.
    id_calls: list[str | None] = []
    score_calls: list[str | None] = []

    class FakeIdentifier:
        def __init__(self, credentials: bytes) -> None:
            self.credentials = credentials

    class SpyArcadeProvider:
        def __init__(self, http_proxy: str | None = None) -> None:
            self.http_proxy = http_proxy

    class SingleUseClient:
        async def identifiers(self, code: str, *, provider: SpyArcadeProvider) -> FakeIdentifier:
            id_calls.append(provider.http_proxy)
            return FakeIdentifier(credentials=b"single-use-cred")

        async def scores(self, identifier: FakeIdentifier, *, provider: SpyArcadeProvider) -> Any:
            score_calls.append(provider.http_proxy)
            assert identifier.credentials == b"single-use-cred"
            if len(score_calls) == 1:
                raise httpx.ConnectError("direct blocked")
            return types.SimpleNamespace(scores=[])

    fake_maimai = types.ModuleType("maimai_py")
    fake_maimai.MaimaiClient = SingleUseClient  # type: ignore[attr-defined]
    fake_maimai.PlayerIdentifier = FakeIdentifier  # type: ignore[attr-defined]
    fake_providers = types.ModuleType("maimai_py.providers")
    fake_providers.ArcadeProvider = SpyArcadeProvider  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maimai_py", fake_maimai)
    monkeypatch.setitem(sys.modules, "maimai_py.providers", fake_providers)

    with SQLiteStore(tmp_path / "single_use.db") as store:
        adapter = ArcadeQrAdapter(
            store=store,
            fallback_proxy="http://tokonly_secret@127.0.0.1:7890",
        )
        await adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAIDSINGLEUSE12345")
        assert id_calls == [None]
        assert score_calls == [None, "http://tokonly_secret@127.0.0.1:7890"]

    # 3. Direct adapter errors redact token-only proxy URLs, headers, and SGWCMAID codes.
    class SecretFailClient:
        async def identifiers(self, code: str, *, provider: SpyArcadeProvider) -> FakeIdentifier:
            raise RuntimeError(
                "http://tokonly_secret@127.0.0.1:7890 "
                "Authorization: Bearer bearer_sec "
                "SGWCMAID2401011234567890ABCDEF"
            )

    fake_maimai.MaimaiClient = SecretFailClient  # type: ignore[attr-defined]
    with SQLiteStore(tmp_path / "redact.db") as store:
        adapter = ArcadeQrAdapter(store=store, http_proxy="http://tokonly_secret@127.0.0.1:7890")
        with pytest.raises(ArcadeQrError) as exc_info:
            await adapter.fetch_player_snapshot(account="me", qr_payload="SGWCMAID2401011234567890ABCDEF")
        err_text = str(exc_info.value)
        assert "tokonly_secret" not in err_text
        assert "bearer_sec" not in err_text
        assert "2401011234567890ABCDEF" not in err_text
        assert "***@127.0.0.1:7890" in err_text
        assert "SGWCMAID***" in err_text

    # 4. RecommenderService forwards custom_ca_bundle even when http_client is injected.
    ca_file = tmp_path / "custom.pem"
    ca_file.write_text("dummy", encoding="utf-8")
    settings = Settings(_env_file=None, data_dir=tmp_path / "svc_ca", custom_ca_bundle=str(ca_file))
    called_bundles: list[str | None] = []
    import ssl

    def spy_build_ssl(custom_ca_bundle: str | None = None, *, environ: Any = None) -> ssl.SSLContext:
        called_bundles.append(custom_ca_bundle)
        return ssl.create_default_context(ssl.Purpose.SERVER_AUTH)

    monkeypatch.setattr("maimai_recommender_mcp.net.router.build_ssl_context", spy_build_ssl)
    async with httpx.AsyncClient() as injected:
        svc = RecommenderService(settings=settings, http_client=injected)
        try:
            assert called_bundles == [str(ca_file)]
        finally:
            await svc.aclose()
