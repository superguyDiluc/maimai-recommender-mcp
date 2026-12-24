"""End-to-end tests for the FastMCP/MCPServer layer and RecommenderService."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import httpx
import mcp.types as mt
import pytest
import respx

from maimai_recommender_mcp.config import Settings
from maimai_recommender_mcp.server import create_server, mcp as default_mcp
from maimai_recommender_mcp.service import RecommenderService, parse_difficulty

EXPECTED_TOOLS = {
    "get_player_talent_tree",
    "get_peer_b50_reference",
    "recommend_by_ds_tiers",
    "explain_chart_fit",
    "sync_player_data",
    "manage_user_prefs",
}

_JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    match = _JSON_BLOCK_RE.search(text)
    assert match is not None, f"Expected JSON block in tool output, got:\n{text[:400]}"
    return json.loads(match.group(1))


def _build_fixture_songs() -> list[dict[str, Any]]:
    return [
        {
            "id": "100",
            "title": "Starlight Slide",
            "type": "SD",
            "ds": [6.0, 9.0, 11.8, 13.7, 14.2],
            "level": ["6", "9", "11+", "13+", "14"],
            "cids": [1000, 1001, 1002, 1003, 1004],
            "charts": [
                {"notes": [100, 10, 10, 5], "charter": "c"},
                {"notes": [200, 20, 20, 10], "charter": "c"},
                {"notes": [350, 30, 50, 15], "charter": "c"},
                {"notes": [360, 40, 190, 30], "charter": "slide_master"},
                {"notes": [500, 50, 220, 40], "charter": "slide_master"},
            ],
            "basic_info": {"artist": "Artist A", "genre": "POPS&アニメ", "bpm": 150, "from": "FESTiVAL", "is_new": False},
        },
        {
            "id": "101",
            "title": "Tap Fury",
            "type": "SD",
            "ds": [6.0, 9.0, 11.5, 13.6],
            "level": ["6", "9", "11+", "13+"],
            "cids": [1010, 1011, 1012, 1013],
            "charts": [
                {"notes": [100, 10, 10, 5], "charter": "c"},
                {"notes": [200, 20, 20, 10], "charter": "c"},
                {"notes": [400, 20, 10, 10], "charter": "c"},
                {"notes": [720, 40, 20, 35], "charter": "tap_master"},
            ],
            "basic_info": {"artist": "Artist B", "genre": "niconico", "bpm": 205, "from": "UNiVERSE", "is_new": False},
        },
        {
            "id": "102",
            "title": "Endurance Stream",
            "type": "SD",
            "ds": [6.0, 9.0, 11.2, 13.7],
            "level": ["6", "9", "11", "13+"],
            "cids": [1020, 1021, 1022, 1023],
            "charts": [
                {"notes": [100, 10, 10, 5], "charter": "c"},
                {"notes": [200, 20, 20, 10], "charter": "c"},
                {"notes": [450, 40, 20, 10], "charter": "c"},
                {"notes": [900, 120, 90, 50], "charter": "stamina_master"},
            ],
            "basic_info": {"artist": "Artist C", "genre": "音ゲー", "bpm": 195, "from": "BUDDiES", "is_new": False},
        },
        {
            "id": "10103",
            "title": "DX Breeze",
            "type": "DX",
            "ds": [7.0, 9.5, 11.8, 13.8],
            "level": ["7", "9+", "11+", "13+"],
            "cids": [1030, 1031, 1032, 1033],
            "charts": [
                {"notes": [100, 10, 10, 20, 5], "charter": "c"},
                {"notes": [180, 20, 20, 40, 10], "charter": "c"},
                {"notes": [300, 30, 40, 80, 15], "charter": "c"},
                {"notes": [320, 60, 180, 140, 30], "charter": "dx_master"},
            ],
            "basic_info": {"artist": "Artist D", "genre": "舞萌", "bpm": 140, "from": "CiRCLE", "is_new": True},
        },
        {
            "id": "10104",
            "title": "Newcomer Jump",
            "type": "DX",
            "ds": [6.5, 9.2, 12.0, 13.6],
            "level": ["6+", "9", "12", "13+"],
            "cids": [1040, 1041, 1042, 1043],
            "charts": [
                {"notes": [100, 10, 10, 20, 5], "charter": "c"},
                {"notes": [180, 20, 20, 40, 10], "charter": "c"},
                {"notes": [300, 30, 40, 80, 15], "charter": "c"},
                {"notes": [480, 60, 120, 110, 25], "charter": "dx_master"},
            ],
            "basic_info": {"artist": "Artist E", "genre": "舞萌", "bpm": 165, "from": "CiRCLE", "is_new": True},
        },
        {
            "id": "10105",
            "title": "Patch Me Up",
            "type": "DX",
            "ds": [6.0, 8.8, 11.0, 13.7],
            "level": ["6", "8+", "11", "13+"],
            "cids": [1050, 1051, 1052, 1053],
            "charts": [
                {"notes": [100, 10, 10, 20, 5], "charter": "c"},
                {"notes": [180, 20, 20, 40, 10], "charter": "c"},
                {"notes": [300, 30, 40, 80, 15], "charter": "c"},
                {"notes": [400, 50, 140, 90, 25], "charter": "dx_master"},
            ],
            "basic_info": {"artist": "Artist F", "genre": "舞萌", "bpm": 135, "from": "CiRCLE", "is_new": True},
        },
    ]


def _build_fixture_stats() -> dict[str, Any]:
    def _entry(fit_diff: float, avg: float, std: float, cnt: int, sss: float, sssp: float) -> dict[str, Any]:
        # dist has 14 buckets: 0..11 non-SSS, 12=SSS, 13=SSS+
        sss_n = round(cnt * sss)
        sssp_n = round(cnt * sssp)
        other_n = max(0, cnt - sss_n - sssp_n)
        dist = [0.0] * 12 + [float(sss_n), float(sssp_n)]
        dist[10] = float(other_n)
        return {
            "cnt": cnt,
            "diff": "13+",
            "fit_diff": fit_diff,
            "avg": avg,
            "avg_dx": 1500.0,
            "std_dev": std,
            "dist": dist,
        }

    return {
        "charts": {
            "100": [{}, {}, {}, _entry(13.45, 99.6, 0.7, 500, 0.30, 0.35), _entry(14.1, 99.1, 0.9, 220, 0.25, 0.20)],
            "101": [{}, {}, {}, _entry(13.55, 99.4, 0.8, 600, 0.28, 0.30)],
            "102": [{}, {}, {}, _entry(13.65, 99.1, 0.9, 450, 0.25, 0.22)],
            "10103": [{}, {}, {}, _entry(13.50, 99.7, 0.6, 700, 0.28, 0.42)],
            "10104": [{}, {}, {}, _entry(13.30, 99.8, 0.6, 800, 0.25, 0.48)],
            "10105": [{}, {}, {}, _entry(13.48, 99.5, 0.7, 550, 0.26, 0.38)],
        },
        "diff_data": {},
    }


def _build_fixture_dxdata() -> dict[str, Any]:
    return {
        "tags": [
            {"id": 1, "localized_name": {"zh-Hans": "星星"}},
            {"id": 2, "localized_name": {"zh-Hans": "交互"}},
            {"id": 3, "localized_name": {"zh-Hans": "耐力"}},
        ],
        "tagSongs": [
            {"song_id": "dsng_100", "sheet_id": "dsht_100_m", "tag_id": 1},
            {"song_id": "dsng_101", "sheet_id": "dsht_101_m", "tag_id": 2},
            {"song_id": "dsng_102", "sheet_id": "dsht_102_m", "tag_id": 3},
            {"song_id": "dsng_10103", "sheet_id": "dsht_10103_m", "tag_id": 1},
        ],
        "aliases": [
            {"song_id": "dsng_100", "name": "星光滑键"},
        ],
        "songs": [
            {
                "id": "dsng_100",
                "title": "Starlight Slide",
                "sheets": [{"id": "dsht_100_m", "type": "std", "difficulty": "master", "internalId": 100}],
            },
            {
                "id": "dsng_101",
                "title": "Tap Fury",
                "sheets": [{"id": "dsht_101_m", "type": "std", "difficulty": "master", "internalId": 101}],
            },
            {
                "id": "dsng_102",
                "title": "Endurance Stream",
                "sheets": [{"id": "dsht_102_m", "type": "std", "difficulty": "master", "internalId": 102}],
            },
            {
                "id": "dsng_10103",
                "title": "DX Breeze",
                "sheets": [{"id": "dsht_10103_m", "type": "dx", "difficulty": "master", "internalId": 10103}],
            },
        ],
    }


def _mock_player_b50(username: str, *, sd: list[dict[str, Any]], dx: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "username": username,
        "nickname": f"Nick-{username}",
        "rating": 14000,
        "charts": {"sd": sd, "dx": dx},
    }


@pytest.mark.asyncio
async def test_server_imports_and_registers_exact_six_tools() -> None:
    tools = await default_mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == EXPECTED_TOOLS


def test_parse_difficulty_variants() -> None:
    assert parse_difficulty(None) is None
    assert parse_difficulty(3) == 3
    assert parse_difficulty("MAS") == 3
    assert parse_difficulty("Re:MASTER") == 4
    assert parse_difficulty("红") == 2
    with pytest.raises(ValueError):
        parse_difficulty(9)
    with pytest.raises(ValueError):
        parse_difficulty("invalid")


@pytest.mark.asyncio
async def test_end_to_end_all_six_tools(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        diving_fish_username="alice",
        diving_fish_import_token="secret-token-alice",
        default_provider="diving_fish",
    )

    alice_records = {
        "username": "alice",
        "nickname": "Alice",
        "records": [
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.55, "dxScore": 1700, "fc": "fc", "fs": ""},
            {"song_id": 101, "title": "Tap Fury", "type": "SD", "level_index": 3, "achievements": 99.60, "dxScore": 1500, "fc": "", "fs": ""},
            {"song_id": 102, "title": "Endurance Stream", "type": "SD", "level_index": 3, "achievements": 98.20, "dxScore": 1300, "fc": "", "fs": ""},
            {"song_id": 10103, "title": "DX Breeze", "type": "DX", "level_index": 3, "achievements": 100.32, "dxScore": 1650, "fc": "fc", "fs": "fs"},
            {"song_id": 10105, "title": "Patch Me Up", "type": "DX", "level_index": 3, "achievements": 99.85, "dxScore": 1550, "fc": "", "fs": ""},
        ],
    }

    peer_bob_b50 = _mock_player_b50(
        "bob",
        sd=[
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.62, "ds": 13.7},
            {"song_id": 101, "title": "Tap Fury", "type": "SD", "level_index": 3, "achievements": 100.12, "ds": 13.6},
        ],
        dx=[
            {"song_id": 10104, "title": "Newcomer Jump", "type": "DX", "level_index": 3, "achievements": 100.55, "ds": 13.6},
        ],
    )

    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        mock.get("https://www.diving-fish.com/api/maimaidxprober/music_data").mock(
            return_value=httpx.Response(200, json=_build_fixture_songs(), headers={"ETag": '"v1"'})
        )
        mock.get("https://www.diving-fish.com/api/maimaidxprober/chart_stats").mock(
            return_value=httpx.Response(200, json=_build_fixture_stats(), headers={"ETag": '"s1"'})
        )
        mock.get("https://miruku.dxrating.net/api/v1/dxdata").mock(
            return_value=httpx.Response(200, json=_build_fixture_dxdata(), headers={"ETag": '"d1"'})
        )
        records_route = mock.get("https://www.diving-fish.com/api/maimaidxprober/player/records").mock(
            return_value=httpx.Response(200, json=alice_records)
        )
        query_route = mock.post("https://www.diving-fish.com/api/maimaidxprober/query/player").mock(
            side_effect=lambda req: (
                httpx.Response(200, json=peer_bob_b50)
                if json.loads(req.content)["username"] == "bob"
                else httpx.Response(403, json={"message": "profile hidden"})
            )
        )

        async with httpx.AsyncClient() as client:
            service = RecommenderService(settings=settings, http_client=client)
            server = create_server(service=service)
            try:
                # 1. Verify exact tool registration on injected server too
                assert {t.name for t in await server.list_tools()} == EXPECTED_TOOLS

                # 2. sync_player_data (default owner -> uses Import-Token full records)
                sync_res = await server.call_tool("sync_player_data", {"force_refresh_catalog": True})
                assert not sync_res.is_error
                sync_data = _extract_json(sync_res.content[0].text)
                assert sync_data["account_key"] == "diving_fish:alice"
                assert sync_data["scores_saved"] == 5
                assert sync_data["is_full_records"] is True
                assert sync_data["catalog"]["tags_matched_charts"] >= 4
                assert records_route.call_count == 1

                # Syncing a DIFFERENT user must NOT send alice's Import-Token
                other_sync = await server.call_tool(
                    "sync_player_data",
                    {"provider": "diving_fish", "account": "bob"},
                )
                assert not other_sync.is_error
                assert records_route.call_count == 1
                assert query_route.call_count == 1

                # 3. get_player_talent_tree WITH PNG radar ImageContent
                talent_res = await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "render_chart": True},
                )
                assert not talent_res.is_error
                assert len(talent_res.content) == 2
                assert isinstance(talent_res.content[0], mt.TextContent)
                assert isinstance(talent_res.content[1], mt.ImageContent)
                assert talent_res.content[1].mime_type == "image/png"
                png_bytes = base64.b64decode(talent_res.content[1].data)
                assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
                talent_data = _extract_json(talent_res.content[0].text)
                assert len(talent_data["dimensions"]) == 6
                assert "radar_svg" not in talent_data

                # render_chart=False omits ImageContent
                talent_no_img = await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "render_chart": False},
                )
                assert len(talent_no_img.content) == 1

                # 4. get_peer_b50_reference — L1 fallback before adding peers (15000-15500 matches ds 13.6-13.8)
                peer_l1 = await server.call_tool(
                    "get_peer_b50_reference",
                    {"target_rating_bucket": "15000-15500", "pool": "all", "top_n": 5, "account": "alice"},
                )
                assert not peer_l1.is_error
                peer_l1_data = _extract_json(peer_l1.content[0].text)
                assert "L1_global_fallback" in peer_l1_data["source_layers_used"]

                # 5. manage_user_prefs: add_peer + refresh_peers (with 1 valid, 1 hidden)
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "add_peer", "payload": {"provider": "diving_fish", "account": "bob", "note": "friend"}},
                )
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "add_peer", "payload": {"provider": "diving_fish", "account": "hidden_user"}},
                )
                refresh_res = await server.call_tool(
                    "manage_user_prefs",
                    {"action": "refresh_peers"},
                )
                assert not refresh_res.is_error
                refresh_data = _extract_json(refresh_res.content[0].text)
                assert len(refresh_data["refreshed"]) == 1
                assert refresh_data["refreshed"][0]["peer_id"] == "diving_fish:bob"
                assert len(refresh_data["errors"]) == 1

                # Peer B50 reference now uses L2 peer group (bucket matched to bob's saved rating)
                bob_rating = refresh_data["refreshed"][0]["last_rating"]
                bucket_low = (bob_rating // 500) * 500
                peer_l2 = await server.call_tool(
                    "get_peer_b50_reference",
                    {
                        "target_rating_bucket": f"{bucket_low}-{bucket_low + 500}",
                        "pool": "all",
                        "top_n": 5,
                        "account": "alice",
                    },
                )
                assert not peer_l2.is_error
                peer_l2_data = _extract_json(peer_l2.content[0].text)
                assert "L2_peer_groups" in peer_l2_data["source_layers_used"]
                assert peer_l2_data["peer_group_count"] == 1
                b15_uids = {e["chart_uid"] for e in peer_l2_data["b15_entries"]}
                assert "10104:dx:3" in b15_uids

                # 6. recommend_by_ds_tiers — auto & custom modes
                auto_rec = await server.call_tool(
                    "recommend_by_ds_tiers",
                    {"strategy": "auto", "target_rating": 15000, "aggression": "balanced", "account": "alice"},
                )
                assert not auto_rec.is_error
                auto_data = _extract_json(auto_rec.content[0].text)
                assert auto_data["strategy"] == "auto"
                assert auto_data["goal_rating"] == 15000
                assert auto_data["ds_min"] <= auto_data["ds_max"]

                custom_rec = await server.call_tool(
                    "recommend_by_ds_tiers",
                    {
                        "strategy": "custom",
                        "ds_min": 13.6,
                        "ds_max": 13.8,
                        "pool": "b15",
                        "per_tier_limit": 3,
                        "account": "alice",
                    },
                )
                assert not custom_rec.is_error
                custom_data = _extract_json(custom_rec.content[0].text)
                assert custom_data["strategy"] == "custom"
                assert custom_data["total_recommendations"] >= 1
                rec_uids = {
                    rec["chart_uid"]
                    for tier in custom_data["tiers"]
                    for rec in tier["recommendations"]
                }
                assert "10104:dx:3" in rec_uids

                # Block chart via manage_user_prefs and confirm recommender excludes it
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "block_chart", "payload": {"chart_uid": "10104:dx:3"}, "account": "alice"},
                )
                blocked_rec = await server.call_tool(
                    "recommend_by_ds_tiers",
                    {"strategy": "custom", "ds_min": 13.6, "ds_max": 13.8, "pool": "b15", "account": "alice"},
                )
                blocked_data = _extract_json(blocked_rec.content[0].text)
                blocked_uids = {
                    rec["chart_uid"]
                    for tier in blocked_data["tiers"]
                    for rec in tier["recommendations"]
                }
                assert "10104:dx:3" not in blocked_uids

                # 7. explain_chart_fit using DXRating alias + string difficulty
                fit_res = await server.call_tool(
                    "explain_chart_fit",
                    {"song_query": "星光滑键", "difficulty": "master", "account": "alice"},
                )
                assert not fit_res.is_error
                fit_data = _extract_json(fit_res.content[0].text)
                assert fit_data["chart"]["chart_uid"] == "100:sd:3"
                assert fit_data["ds"] == 13.7
                assert fit_data["fit_diff"] == 13.45
                assert "星星" in fit_data["chart"]["tags"]
                assert fit_data["current_achievement"] == 100.55

                # Unplayed chart exposes exact official SS+/SSS/SSS+ gains
                fit_unplayed = await server.call_tool(
                    "explain_chart_fit",
                    {"song_query": "Newcomer Jump", "difficulty": "mas", "account": "alice"},
                )
                fit_unplayed_data = _extract_json(fit_unplayed.content[0].text)
                assert fit_unplayed_data["current_achievement"] is None
                assert len(fit_unplayed_data["target_gains"]) >= 1

                # 8. manage_user_prefs: playlists, tags, remove_peer, list
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "block_tag", "payload": {"tag": "耐力"}, "account": "alice"},
                )
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "unblock_tag", "payload": {"tag": "耐力"}, "account": "alice"},
                )
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "unblock_chart", "payload": {"chart_uid": "10104:dx:3"}, "account": "alice"},
                )
                save_pl = await server.call_tool(
                    "manage_user_prefs",
                    {
                        "action": "save_playlist",
                        "payload": {"id": "pl1", "name": "Friday Push", "chart_uids": ["10103:dx:3", "10104:dx:3"]},
                        "account": "alice",
                    },
                )
                assert _extract_json(save_pl.content[0].text)["playlist"]["id"] == "pl1"

                upd_pl = await server.call_tool(
                    "manage_user_prefs",
                    {
                        "action": "update_playlist_status",
                        "payload": {"playlist_id": "pl1", "chart_uid": "10104:dx:3", "status": "done"},
                        "account": "alice",
                    },
                )
                assert _extract_json(upd_pl.content[0].text)["playlist"]["status"]["10104:dx:3"] == "done"

                list_res = await server.call_tool("manage_user_prefs", {"action": "list", "account": "alice"})
                list_data = _extract_json(list_res.content[0].text)
                assert len(list_data["peers"]) == 2
                assert list_data["prefs"]["blocked_charts"] == []
                assert len(list_data["playlists"]) == 1

                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "delete_playlist", "payload": {"playlist_id": "pl1"}, "account": "alice"},
                )
                await server.call_tool(
                    "manage_user_prefs",
                    {"action": "remove_peer", "payload": {"peer_id": "diving_fish:hidden_user"}},
                )
                final_list = _extract_json(
                    (await server.call_tool("manage_user_prefs", {"action": "list", "account": "alice"})).content[0].text
                )
                assert len(final_list["peers"]) == 1
                assert final_list["playlists"] == []
            finally:
                service.close()
