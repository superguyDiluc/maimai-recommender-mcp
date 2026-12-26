"""End-to-end tests for the MCPServer layer (8 typed tools) and RecommenderService."""

from __future__ import annotations

import base64
import json
import logging
import sqlite3
import ssl
from pathlib import Path
from typing import Any

import httpx
import mcp.types as mt
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from starlette.testclient import TestClient

from maimai_recommender_mcp.adapters.arcade_qr import ArcadeDependencyError, ArcadeQrError
from maimai_recommender_mcp.adapters.diving_fish import DivingFishError
from maimai_recommender_mcp.adapters.dxrating import DXRatingError
from maimai_recommender_mcp.adapters.lxns import LxnsError
from maimai_recommender_mcp.config import Settings
from maimai_recommender_mcp.server import (
    CANONICAL_DXRATING_TAGS,
    _sanitize_error_message,
    _to_tool_error,
    create_http_app,
    create_server,
    mcp as default_mcp,
)
from maimai_recommender_mcp.service import RecommenderService, parse_difficulty

EXPECTED_TOOLS = {
    "get_player_talent_tree",
    "get_peer_b50_reference",
    "recommend_by_ds_tiers",
    "explain_chart_fit",
    "sync_player_data",
    "manage_peer_group",
    "manage_blacklist",
    "manage_playlists",
}

EXPECTED_TAGS = [
    "错位",
    "转圈",
    "绝赞段",
    "扫键",
    "散打",
    "交互",
    "反手",
    "一笔画",
    "水",
    "诈称谱",
    "星星谱",
    "键盘谱",
    "底力谱",
    "跳拍",
    "纵连",
    "爆发",
    "拆弹",
    "体力谱",
    "高物量",
    "定拍",
    "大位移",
]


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


def _assert_markdown_only(result: Any) -> str:
    """Ensure utility tool responses return markdown without JSON fences or structuredContent."""
    assert not result.is_error
    assert result.structured_content is None
    assert len(result.content) >= 1
    assert isinstance(result.content[0], mt.TextContent)
    text = result.content[0].text
    assert "```json" not in text
    return text


def _assert_dual_channel(
    result: Any,
    *,
    expect_image: bool,
    tool_name: str,
) -> tuple[str, dict[str, Any]]:
    """Verify core analytics tool returns standard MCP content + compact structuredContent."""
    assert not result.is_error
    assert isinstance(result.structured_content, dict)
    assert result.structured_content.get("tool") == tool_name
    assert len(result.content) >= 1
    assert isinstance(result.content[0], mt.TextContent)
    text = result.content[0].text
    assert "```json" not in text
    serialized = json.dumps(result.structured_content, ensure_ascii=False)
    assert "data:image/" not in serialized
    assert "<svg" not in serialized
    if expect_image:
        assert len(result.content) == 2
        assert isinstance(result.content[1], mt.ImageContent)
        assert result.content[1].mime_type in ("image/png", "image/webp", "image/svg+xml")
    else:
        assert len(result.content) == 1
    return text, result.structured_content


def _find_numeric_bounds(prop_schema: dict[str, Any]) -> tuple[float | int | None, float | int | None]:
    """Extract (minimum, maximum) from either a direct schema or Pydantic's anyOf nullable wrapper."""
    if "minimum" in prop_schema or "maximum" in prop_schema:
        return prop_schema.get("minimum"), prop_schema.get("maximum")
    for branch in prop_schema.get("anyOf", ()):
        if "minimum" in branch or "maximum" in branch:
            return branch.get("minimum"), branch.get("maximum")
    return None, None


@pytest.mark.asyncio
async def test_server_registers_eight_tools_with_schemas_and_annotations() -> None:
    tools = await default_mcp.list_tools()
    by_name = {t.name: t for t in tools}
    assert set(by_name.keys()) == EXPECTED_TOOLS
    assert len(EXPECTED_TAGS) == 21

    # No output_schema on any tool (structured_output=False everywhere).
    for name, tool in by_name.items():
        assert tool.output_schema is None, f"{name} should disable structured_output"
        assert tool.annotations is not None, f"{name} should declare ToolAnnotations"
        props = tool.input_schema.get("properties", {})
        for param_name, prop_schema in props.items():
            assert prop_schema.get("description"), f"{name}.{param_name} missing description"

    # Verify exact ToolAnnotations per tool.
    for ro_name in ("get_player_talent_tree", "get_peer_b50_reference", "recommend_by_ds_tiers", "explain_chart_fit"):
        ann = by_name[ro_name].annotations
        assert ann is not None
        assert (ann.read_only_hint, ann.destructive_hint, ann.idempotent_hint, ann.open_world_hint) == (
            True,
            False,
            True,
            False,
        )

    for sync_name in ("sync_player_data", "manage_peer_group"):
        ann = by_name[sync_name].annotations
        assert ann is not None
        assert (ann.read_only_hint, ann.destructive_hint, ann.idempotent_hint, ann.open_world_hint) == (
            False,
            False,
            True,
            True,
        )

    bl_ann = by_name["manage_blacklist"].annotations
    assert bl_ann is not None
    assert (bl_ann.read_only_hint, bl_ann.destructive_hint, bl_ann.idempotent_hint, bl_ann.open_world_hint) == (
        False,
        False,
        True,
        False,
    )

    pl_ann = by_name["manage_playlists"].annotations
    assert pl_ann is not None
    assert (pl_ann.read_only_hint, pl_ann.destructive_hint, pl_ann.idempotent_hint, pl_ann.open_world_hint) == (
        False,
        True,
        False,
        False,
    )

    # Verify numeric bounds.
    assert _find_numeric_bounds(by_name["get_peer_b50_reference"].input_schema["properties"]["top_n"]) == (1, 50)
    rec_props = by_name["recommend_by_ds_tiers"].input_schema["properties"]
    assert _find_numeric_bounds(rec_props["per_tier_limit"]) == (1, 20)
    assert _find_numeric_bounds(rec_props["recall_size"]) == (1, 50)
    assert _find_numeric_bounds(rec_props["min_gain"]) == (0, 100)
    assert _find_numeric_bounds(rec_props["target_rating"]) == (1000, 20000)
    assert _find_numeric_bounds(rec_props["ds_min"]) == (1.0, 16.0)
    assert _find_numeric_bounds(rec_props["ds_max"]) == (1.0, 16.0)
    assert _find_numeric_bounds(rec_props["max_tiers"]) == (1, 10)
    for core_name in ("get_player_talent_tree", "get_peer_b50_reference", "recommend_by_ds_tiers", "explain_chart_fit"):
        core_props = by_name[core_name].input_schema["properties"]
        assert "output_format" in core_props
        assert "save_to_file" in core_props

    # Verify canonical 21 DXRating tags appear in all tag-filtering parameter descriptions.
    for tool_name, param_name in (
        ("recommend_by_ds_tiers", "include_tags"),
        ("recommend_by_ds_tiers", "exclude_tags"),
        ("manage_blacklist", "tags"),
    ):
        desc = by_name[tool_name].input_schema["properties"][param_name]["description"]
        for tag in EXPECTED_TAGS:
            assert tag in desc, f"Missing canonical tag {tag!r} in {tool_name}.{param_name}"
    assert len(CANONICAL_DXRATING_TAGS.split("、")) == 21

    # Verify format hints on key string parameters.
    assert "14000-14500" in by_name["get_peer_b50_reference"].input_schema["properties"]["target_rating_bucket"]["description"]
    assert "SGWCMAID" in by_name["sync_player_data"].input_schema["properties"]["qr_payload"]["description"]
    for diff_tool in ("explain_chart_fit", "manage_blacklist"):
        diff_desc = by_name[diff_tool].input_schema["properties"]["difficulty"]["description"]
        assert "0-4" in diff_desc and "master" in diff_desc and "紫" in diff_desc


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


def test_to_tool_error_mappings() -> None:
    cases = [
        (ValueError("bad input"), "bad input"),
        (ArcadeDependencyError("no maimai-py"), "uv sync --extra qr"),
        (ArcadeQrError("expired"), "SGWCMAID"),
        (DivingFishError("403 forbidden"), "DIVING_FISH_IMPORT_TOKEN"),
        (DXRatingError("502 bad gateway"), "DXRating"),
        (LxnsError("unauthorized"), "LXNS_API_TOKEN"),
        (httpx.TimeoutException("timed out"), "超时"),
        (httpx.ConnectError("dns fail"), "网络错误"),
        (OSError("permission denied"), "DATA_DIR"),
    ]
    for exc, expected_substr in cases:
        err = _to_tool_error(exc)
        assert isinstance(err, ToolError)
        assert expected_substr in str(err)


@pytest.mark.asyncio
async def test_end_to_end_all_eight_tools(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        diving_fish_username="alice",
        diving_fish_import_token="secret-token-alice",
        default_provider="diving_fish",
        auto_download_fonts=False,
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
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": [{"song_id": 100, "aliases": ["星光"]}]})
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
        mock.get(url__regex=r"https://assets2\.lxns\.net/maimai/jacket/.*").mock(
            return_value=httpx.Response(404)
        )
        mock.get(url__regex=r"https://www\.diving-fish\.com/covers/.*").mock(
            return_value=httpx.Response(404)
        )

        async with httpx.AsyncClient() as client:
            service = RecommenderService(settings=settings, http_client=client)
            server = create_server(service=service)
            try:
                assert {t.name for t in await server.list_tools()} == EXPECTED_TOOLS

                # 1. sync_player_data (default owner -> Import-Token full records)
                sync_md = _assert_markdown_only(
                    await server.call_tool("sync_player_data", {"force_refresh_catalog": True})
                )
                assert "diving_fish:alice" in sync_md
                assert "全量历史记录" in sync_md
                assert "5" in sync_md
                assert records_route.call_count == 1

                # Syncing a DIFFERENT user must NOT send alice's Import-Token
                other_md = _assert_markdown_only(
                    await server.call_tool("sync_player_data", {"provider": "diving_fish", "account": "bob"})
                )
                assert "diving_fish:bob" in other_md
                assert records_route.call_count == 1
                assert query_route.call_count == 1

                # 2. get_player_talent_tree WITH poster ImageContent (SVG fallback when no CJK font)
                talent_res = await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "render_chart": True},
                )
                talent_md, talent_struct = _assert_dual_channel(
                    talent_res,
                    expect_image=True,
                    tool_name="get_player_talent_tree",
                )
                assert "个人天赋树" in talent_md
                assert talent_struct["account_key"] == "diving_fish:alice"
                assert talent_struct["is_full_records"] is True
                assert len(talent_struct["dimensions"]) == 7
                raw_img = base64.b64decode(talent_res.content[1].data)
                if talent_res.content[1].mime_type == "image/png":
                    assert raw_img.startswith(b"\x89PNG\r\n\x1a\n")
                else:
                    assert b"<svg " in raw_img and "个人天赋树".encode("utf-8") in raw_img

                talent_no_img = await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "render_chart": False},
                )
                _assert_dual_channel(
                    talent_no_img,
                    expect_image=False,
                    tool_name="get_player_talent_tree",
                )

                # 3. get_peer_b50_reference — L1 fallback before adding peers
                peer_l1_md, peer_l1_struct = _assert_dual_channel(
                    await server.call_tool(
                        "get_peer_b50_reference",
                        {"target_rating_bucket": "15000-15500", "pool": "all", "top_n": 5, "account": "alice", "output_format": "text"},
                    ),
                    expect_image=False,
                    tool_name="get_peer_b50_reference",
                )
                assert "L1_global_fallback" in peer_l1_md
                assert ":dx:3" in peer_l1_md or ":sd:3" in peer_l1_md
                assert peer_l1_struct["source_layers_used"] == ["L1_global_fallback"]

                # 4. manage_peer_group: add, refresh, list
                add_bob_md = _assert_markdown_only(
                    await server.call_tool(
                        "manage_peer_group",
                        {"action": "add", "provider": "diving_fish", "account": "bob", "note": "friend"},
                    )
                )
                assert "diving_fish:bob" in add_bob_md
                await server.call_tool(
                    "manage_peer_group",
                    {"action": "add", "provider": "diving_fish", "account": "hidden_user"},
                )
                refresh_md = _assert_markdown_only(
                    await server.call_tool("manage_peer_group", {"action": "refresh"})
                )
                assert "成功 **`1`** / 共 `2` 人" in refresh_md
                assert "diving_fish:bob" in refresh_md
                assert "diving_fish:hidden_user" in refresh_md

                bob_peer = next(p for p in service.store.list_peers() if p.peer_id == "diving_fish:bob")
                assert bob_peer.last_rating is not None
                bucket_low = (bob_peer.last_rating // 500) * 500
                peer_l2_md, peer_l2_struct = _assert_dual_channel(
                    await server.call_tool(
                        "get_peer_b50_reference",
                        {
                            "target_rating_bucket": f"{bucket_low}-{bucket_low + 500}",
                            "pool": "all",
                            "top_n": 5,
                            "account": "alice",
                            "output_format": "text",
                        },
                    ),
                    expect_image=False,
                    tool_name="get_peer_b50_reference",
                )
                assert "L2_peer_groups" in peer_l2_md
                assert "10104:dx:3" in peer_l2_md
                assert "10104:dx:3" in {e["chart_uid"] for e in peer_l2_struct["b15_entries"]}

                # 5. recommend_by_ds_tiers — auto & custom modes (chart_uid in markdown + structured)
                auto_md, auto_struct = _assert_dual_channel(
                    await server.call_tool(
                        "recommend_by_ds_tiers",
                        {"strategy": "auto", "target_rating": 15000, "aggression": "balanced", "account": "alice", "output_format": "text"},
                    ),
                    expect_image=False,
                    tool_name="recommend_by_ds_tiers",
                )
                assert "当前 Rating" in auto_md
                assert auto_struct["goal_rating"] == 15000

                custom_md, custom_struct = _assert_dual_channel(
                    await server.call_tool(
                        "recommend_by_ds_tiers",
                        {
                            "strategy": "custom",
                            "ds_min": 13.6,
                            "ds_max": 13.8,
                            "pool": "b15",
                            "per_tier_limit": 3,
                            "account": "alice",
                            "output_format": "text",
                        },
                    ),
                    expect_image=False,
                    tool_name="recommend_by_ds_tiers",
                )
                assert "10104:dx:3" in custom_md
                all_uids = {
                    r["chart_uid"]
                    for t in custom_struct["tiers"]
                    for r in t["recommendations"]
                }
                assert "10104:dx:3" in all_uids

                # 6. manage_blacklist — block chart & verify recommender excludes it
                bl_add_md = _assert_markdown_only(
                    await server.call_tool(
                        "manage_blacklist",
                        {"action": "block_chart", "chart_uids": ["10104:dx:3"], "account": "alice"},
                    )
                )
                assert "10104:dx:3" in bl_add_md
                blocked_md, blocked_struct = _assert_dual_channel(
                    await server.call_tool(
                        "recommend_by_ds_tiers",
                        {"strategy": "custom", "ds_min": 13.6, "ds_max": 13.8, "pool": "b15", "account": "alice", "output_format": "text"},
                    ),
                    expect_image=False,
                    tool_name="recommend_by_ds_tiers",
                )
                assert "10104:dx:3" not in blocked_md
                assert "10104:dx:3" not in {
                    r["chart_uid"] for t in blocked_struct["tiers"] for r in t["recommendations"]
                }

                # Also test block_tag / unblock_tag / unblock_chart / list
                _assert_markdown_only(
                    await server.call_tool("manage_blacklist", {"action": "block_tag", "tags": ["耐力"], "account": "alice"})
                )
                bl_list_md = _assert_markdown_only(
                    await server.call_tool("manage_blacklist", {"action": "list", "account": "alice"})
                )
                assert "10104:dx:3" in bl_list_md and "耐力" in bl_list_md

                _assert_markdown_only(
                    await server.call_tool("manage_blacklist", {"action": "unblock_tag", "tags": ["耐力"], "account": "alice"})
                )
                _assert_markdown_only(
                    await server.call_tool("manage_blacklist", {"action": "unblock_chart", "chart_uids": ["10104:dx:3"], "account": "alice"})
                )
                bl_empty_md = _assert_markdown_only(
                    await server.call_tool("manage_blacklist", {"action": "list", "account": "alice"})
                )
                assert "`0`" in bl_empty_md

                # 7. explain_chart_fit using DXRating alias + string difficulty
                fit_md, fit_struct = _assert_dual_channel(
                    await server.call_tool(
                        "explain_chart_fit",
                        {"song_query": "星光滑键", "difficulty": "master", "account": "alice", "output_format": "text"},
                    ),
                    expect_image=False,
                    tool_name="explain_chart_fit",
                )
                assert "100:sd:3" in fit_md
                assert "13.7" in fit_md and "13.45" in fit_md
                assert "星星" in fit_md and "100.55" in fit_md
                assert "6 维属性影响" not in fit_md
                assert fit_struct["chart_uid"] == "100:sd:3"
                assert fit_struct["ds"] == pytest.approx(13.7)

                fit_unplayed_md, fit_unplayed_struct = _assert_dual_channel(
                    await server.call_tool(
                        "explain_chart_fit",
                        {"song_query": "Newcomer Jump", "difficulty": "mas", "account": "alice", "output_format": "text"},
                    ),
                    expect_image=False,
                    tool_name="explain_chart_fit",
                )
                assert "10104:dx:3" in fit_unplayed_md
                assert "未游玩" in fit_unplayed_md
                assert fit_unplayed_struct["current_achievement"] is None

                # 8. manage_playlists: save, update_status, list, delete
                save_md = _assert_markdown_only(
                    await server.call_tool(
                        "manage_playlists",
                        {
                            "action": "save",
                            "playlist_id": "pl1",
                            "name": "Friday Push",
                            "chart_uids": ["10103:dx:3", "10104:dx:3"],
                            "account": "alice",
                        },
                    )
                )
                assert "Friday Push" in save_md and "pl1" in save_md

                upd_md = _assert_markdown_only(
                    await server.call_tool(
                        "manage_playlists",
                        {
                            "action": "update_status",
                            "playlist_id": "pl1",
                            "chart_uid": "10104:dx:3",
                            "status": "done",
                            "account": "alice",
                        },
                    )
                )
                assert "10104:dx:3" in upd_md and "done" in upd_md

                pl_list_md = _assert_markdown_only(
                    await server.call_tool("manage_playlists", {"action": "list", "account": "alice"})
                )
                assert "Friday Push" in pl_list_md and "已完成 `1` 首" in pl_list_md

                del_md = _assert_markdown_only(
                    await server.call_tool("manage_playlists", {"action": "delete", "playlist_id": "pl1", "account": "alice"})
                )
                assert "pl1" in del_md

                # Remove peer & verify final peer list
                _assert_markdown_only(
                    await server.call_tool("manage_peer_group", {"action": "remove", "peer_id": "diving_fish:hidden_user"})
                )
                peers_final_md = _assert_markdown_only(
                    await server.call_tool("manage_peer_group", {"action": "list"})
                )
                assert "diving_fish:bob" in peers_final_md
                assert "diving_fish:hidden_user" not in peers_final_md

                # 9. Verify adapter/domain failure during tool call surfaces as actionable ToolError
                with pytest.raises(ToolError, match="custom"):
                    await server.call_tool(
                        "recommend_by_ds_tiers",
                        {"strategy": "custom", "account": "alice"},
                    )
                with pytest.raises(ToolError, match="account"):
                    await server.call_tool("manage_peer_group", {"action": "add"})
                with pytest.raises(ToolError, match="chart_uids"):
                    await server.call_tool("manage_blacklist", {"action": "block_chart", "account": "alice"})
                with pytest.raises(ToolError, match="playlist_id"):
                    await server.call_tool("manage_playlists", {"action": "delete", "account": "alice"})
            finally:
                service.close()


@pytest.mark.asyncio
async def test_lifespan_manages_and_closes_owned_resources(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "lifespan_data")
    server = create_server(settings=settings)
    lifespan_cm = server._lowlevel_server.lifespan(server._lowlevel_server)

    async with lifespan_cm as app_ctx:
        assert app_ctx.owns_resources is True
        assert app_ctx.router is not None
        # Service shares the lifespan-owned SmartHttpRouter across adapters.
        assert app_ctx.service.diving_fish._router is app_ctx.router
        assert app_ctx.service.dxrating._router is app_ctx.router
        assert app_ctx.service.lxns._router is app_ctx.router
        direct_client = app_ctx.router._get_direct_client()
        assert direct_client.is_closed is False
        managed_store = app_ctx.service.store

    assert direct_client.is_closed is True
    # Confirm SQLite connection was closed on shutdown.
    with pytest.raises(Exception):
        managed_store.list_accounts()


@pytest.mark.asyncio
async def test_lifespan_does_not_close_injected_service(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "injected_data")
    service = RecommenderService(settings=settings)
    try:
        server = create_server(service=service)
        async with server._lowlevel_server.lifespan(server._lowlevel_server) as app_ctx:
            assert app_ctx.owns_resources is False
            assert app_ctx.service is service
        # Caller's injected store must remain usable.
        assert service.store.list_accounts() == []
    finally:
        service.close()


@pytest.mark.asyncio
async def test_streamable_http_tool_error_conversion(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "err_data",
        diving_fish_username="alice",
        default_provider="diving_fish",
    )
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        mock.get("https://www.diving-fish.com/api/maimaidxprober/music_data").mock(
            return_value=httpx.Response(503, json={"message": "service unavailable"})
        )
        server = create_server(settings=settings)
        async with server._lowlevel_server.lifespan(server._lowlevel_server):
            with pytest.raises(ToolError, match="503"):
                await server.call_tool("sync_player_data", {"force_refresh_catalog": True})


def test_streamable_http_bearer_auth_and_warnings(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    secret = "super-secret-mcp-token"
    auth_settings = Settings(
        data_dir=tmp_path / "http_auth",
        mcp_transport="streamable-http",
        mcp_host="127.0.0.1",
        mcp_port=8765,
        mcp_auth_token=secret,
    )
    server = create_server(settings=auth_settings)
    app = create_http_app(server, settings=auth_settings)

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    }
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Missing token -> 401
        r_missing = client.post("/mcp", json=init_payload, headers=headers)
        assert r_missing.status_code == 401
        assert r_missing.headers.get("www-authenticate") == "Bearer"

        # Wrong token -> 401
        r_wrong = client.post(
            "/mcp",
            json=init_payload,
            headers={**headers, "Authorization": "Bearer wrong-token"},
        )
        assert r_wrong.status_code == 401

        # Non-Bearer scheme -> 401
        r_basic = client.post(
            "/mcp",
            json=init_payload,
            headers={**headers, "Authorization": f"Basic {secret}"},
        )
        assert r_basic.status_code == 401

        # Valid Bearer token -> allowed into MCP app (200)
        r_ok = client.post(
            "/mcp",
            json=init_payload,
            headers={**headers, "Authorization": f"Bearer {secret}"},
        )
        assert r_ok.status_code == 200
        assert "maimai-recommender-mcp" in r_ok.text

    # Non-loopback host without MCP_AUTH_TOKEN logs a warning
    warn_settings = Settings(
        data_dir=tmp_path / "http_warn",
        mcp_transport="streamable-http",
        mcp_host="0.0.0.0",
        mcp_port=8765,
        mcp_auth_token=None,
    )
    with caplog.at_level(logging.WARNING):
        create_http_app(create_server(settings=warn_settings), settings=warn_settings)
    assert any("MCP_AUTH_TOKEN" in rec.message for rec in caplog.records)

    # Loopback host without MCP_AUTH_TOKEN stays zero-config (no warning, passes straight through)
    caplog.clear()
    local_settings = Settings(
        data_dir=tmp_path / "http_local",
        mcp_transport="streamable-http",
        mcp_host="127.0.0.1",
        mcp_port=8765,
        mcp_auth_token=None,
    )
    local_app = create_http_app(create_server(settings=local_settings), settings=local_settings)
    with caplog.at_level(logging.WARNING):
        with TestClient(local_app, base_url="http://127.0.0.1:8765") as client:
            r_local = client.post("/mcp", json=init_payload, headers=headers)
            assert r_local.status_code == 200
    assert not any("MCP_AUTH_TOKEN" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_sync_player_data_dxrating_timeout_surfaces_warning(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "dx_timeout_data",
        diving_fish_username="alice",
        diving_fish_import_token="secret-token-alice",
        default_provider="diving_fish",
        network_mode="direct",
    )
    alice_records = {
        "username": "alice",
        "nickname": "Alice",
        "records": [
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.55, "dxScore": 1700},
            {"song_id": 10103, "title": "DX Breeze", "type": "DX", "level_index": 3, "achievements": 100.32, "dxScore": 1650},
        ],
    }

    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        mock.get("https://www.diving-fish.com/api/maimaidxprober/music_data").mock(
            return_value=httpx.Response(200, json=_build_fixture_songs(), headers={"ETag": '"v1"'})
        )
        mock.get("https://www.diving-fish.com/api/maimaidxprober/chart_stats").mock(
            return_value=httpx.Response(200, json=_build_fixture_stats(), headers={"ETag": '"s1"'})
        )
        mock.get("https://miruku.dxrating.net/api/v1/dxdata").mock(
            side_effect=httpx.ReadTimeout("dxrating timed out")
        )
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": []})
        )
        mock.get("https://www.diving-fish.com/api/maimaidxprober/player/records").mock(
            return_value=httpx.Response(200, json=alice_records)
        )

        server = create_server(settings=settings)
        async with server._lowlevel_server.lifespan(server._lowlevel_server) as app_ctx:
            # Speed up retry backoff in test
            assert app_ctx.router is not None
            app_ctx.router.backoff_base_sec = 0.0
            sync_md = _assert_markdown_only(
                await server.call_tool("sync_player_data", {"force_refresh_catalog": True})
            )
            assert "diving_fish:alice" in sync_md
            assert "failed_fallback" in sync_md
            assert "OVERSEAS_PROXY" in sync_md
            assert "DXRATING_DATA_URL" in sync_md
            assert app_ctx.service.store.load_player_snapshot("diving_fish:alice") is not None


@pytest.mark.asyncio
async def test_talent_tree_7d_radar_and_empty_slot_notice(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "talent_7d_data",
        diving_fish_username="alice",
        diving_fish_import_token="secret-token-alice",
        default_provider="diving_fish",
        network_mode="direct",
        auto_download_fonts=False,
    )
    alice_records = {
        "username": "alice",
        "nickname": "Alice",
        "records": [
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.55, "dxScore": 1700},
            {"song_id": 101, "title": "Tap Fury", "type": "SD", "level_index": 3, "achievements": 99.80, "dxScore": 1520},
            {"song_id": 102, "title": "Endurance Stream", "type": "SD", "level_index": 3, "achievements": 99.20, "dxScore": 1400},
            {"song_id": 10103, "title": "DX Breeze", "type": "DX", "level_index": 3, "achievements": 100.32, "dxScore": 1650},
            {"song_id": 10105, "title": "Patch Me Up", "type": "DX", "level_index": 3, "achievements": 99.85, "dxScore": 1550},
        ],
    }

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
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": []})
        )
        mock.get("https://www.diving-fish.com/api/maimaidxprober/player/records").mock(
            return_value=httpx.Response(200, json=alice_records)
        )
        mock.get(url__regex=r"https://assets2\.lxns\.net/maimai/jacket/.*").mock(
            return_value=httpx.Response(404)
        )
        mock.get(url__regex=r"https://www\.diving-fish\.com/covers/.*").mock(
            return_value=httpx.Response(404)
        )

        server = create_server(settings=settings)
        async with server._lowlevel_server.lifespan(server._lowlevel_server):
            await server.call_tool("sync_player_data", {"force_refresh_catalog": True})
            talent_res = await server.call_tool(
                "get_player_talent_tree",
                {"account": "alice", "render_chart": True},
            )
            talent_md, talent_struct = _assert_dual_channel(
                talent_res,
                expect_image=True,
                tool_name="get_player_talent_tree",
            )
            assert "空槽" in talent_md
            assert "高速爆发" in talent_md
            assert "低中速控准" in talent_md
            assert "绝赞密度" in talent_md
            assert len(talent_struct["dimensions"]) == 7
            raw_img = base64.b64decode(talent_res.content[1].data)
            if talent_res.content[1].mime_type == "image/png":
                assert raw_img.startswith(b"\x89PNG\r\n\x1a\n")
            else:
                assert b"<svg " in raw_img and "个人天赋树".encode("utf-8") in raw_img


@pytest.mark.asyncio
async def test_refresh_peers_runs_concurrently_with_semaphore_4(tmp_path: Path) -> None:
    import asyncio
    from datetime import datetime, timezone

    from maimai_recommender_mcp.adapters.base import ScoreAdapter
    from maimai_recommender_mcp.schema import PeerGroupMember, PlayerSnapshot

    in_flight = 0
    max_in_flight = 0

    class SlowPeerAdapter(ScoreAdapter):
        name = "diving_fish"

        async def fetch_player_snapshot(self, account: str | None = None, **kwargs: Any) -> PlayerSnapshot:
            return await self.fetch_peer_bests(account or "x")

        async def fetch_peer_bests(self, account: str, **kwargs: Any) -> PlayerSnapshot:
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            await asyncio.sleep(0.04)
            in_flight -= 1
            return PlayerSnapshot(
                account_key=f"diving_fish:{account}",
                source="diving_fish",
                display_name=account,
                total_rating=14000,
                scores=[],
                synced_at=datetime.now(timezone.utc),
            )

    settings = Settings(data_dir=tmp_path / "peer_conc")
    service = RecommenderService(settings=settings, diving_fish=SlowPeerAdapter())  # type: ignore[arg-type]
    try:
        for i in range(6):
            service.store.add_peer(
                PeerGroupMember(peer_id=f"diving_fish:p{i}", provider="diving_fish", account=f"p{i}")
            )
        md, res = await service.manage_peer_group(action="refresh")
        assert len(res["refreshed"]) == 6
        assert not res["errors"]
        assert 2 <= max_in_flight <= 4
        assert "成功 **`6`** / 共 `6` 人" in md
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_case_insensitive_account_and_import_token_only_sync(tmp_path: Path) -> None:
    alice_records = {
        "username": "alice",
        "nickname": "Alice",
        "records": [
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.55, "dxScore": 1700},
        ],
    }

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
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": []})
        )
        rec_route = mock.get("https://www.diving-fish.com/api/maimaidxprober/player/records").mock(
            return_value=httpx.Response(200, json=alice_records)
        )

        # Case 1: Username case mismatch ("Alice" in settings vs "alice" returned by API)
        s1 = Settings(
            data_dir=tmp_path / "case_user",
            diving_fish_username="Alice",
            diving_fish_import_token="tok-alice",
            network_mode="direct",
        )
        svc1 = RecommenderService(settings=s1)
        try:
            _md, payload = await svc1.sync_player_data(account="ALICE")
            assert payload["is_full_records"] is True
            assert payload["account_key"] == "diving_fish:alice"
            assert rec_route.call_count == 1
            assert svc1._resolve_account_key("Alice") == "diving_fish:alice"
            assert svc1._resolve_account_key(None) == "diving_fish:alice"
            _md_bl, bl = svc1.manage_blacklist(action="list", account="Alice")
            assert bl["account_key"] == "diving_fish:alice"
            assert "星星" in bl["available_tags"]
            assert "当前曲库可用标签" in _md_bl
        finally:
            await svc1.aclose()

        # Case 2: Import-Token only (username unset) still uses full records
        s2 = Settings(
            data_dir=tmp_path / "token_only",
            diving_fish_username=None,
            diving_fish_import_token="tok-only",
            network_mode="direct",
        )
        svc2 = RecommenderService(settings=s2)
        try:
            _md2, payload2 = await svc2.sync_player_data()
            assert payload2["is_full_records"] is True
            assert rec_route.call_count == 2
        finally:
            await svc2.aclose()


@pytest.mark.asyncio
async def test_pluggable_score_adapter_and_future_version_bounds(tmp_path: Path) -> None:
    from datetime import datetime, timezone

    from maimai_recommender_mcp.adapters.base import ScoreAdapter
    from maimai_recommender_mcp.schema import CanonicalScore, PlayerSnapshot

    class CustomMockAdapter(ScoreAdapter):
        name = "mock_v2"

        async def fetch_player_snapshot(self, account: str | None = None, **kwargs: Any) -> PlayerSnapshot:
            acct = account or "default"
            return PlayerSnapshot(
                account_key=f"mock_v2:{acct}",
                source="mock_v2",
                display_name=acct,
                total_rating=308,
                b35_rating=308,
                b35_floor=308,
                scores=[
                    CanonicalScore(
                        chart_uid="100:sd:3",
                        achievement=100.5,
                        dx_score=1700,
                        official_rating=308,
                        source="mock_v2",
                        synced_at=datetime.now(timezone.utc),
                        is_b15=False,
                        in_b50=True,
                    )
                ],
                b35_uids=["100:sd:3"],
                is_full_records=True,
                synced_at=datetime.now(timezone.utc),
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
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": []})
        )

        settings = Settings(data_dir=tmp_path / "pluggable", network_mode="direct")
        service = RecommenderService(settings=settings)
        service.registry.register_score(CustomMockAdapter())
        try:
            _md, payload = await service.sync_player_data(provider="mock_v2", account="hero")  # type: ignore[arg-type]
            assert payload["account_key"] == "mock_v2:hero"
            # Dynamic lookup traverses registry.list_scores() with no hardcoded provider list
            assert service._resolve_account_key("hero") == "mock_v2:hero"

            # Verify server accepts version-safe bounds (ds_max=15.5, target_rating=18000)
            server = create_server(service=service)
            md_custom, _ = _assert_dual_channel(
                await server.call_tool(
                    "recommend_by_ds_tiers",
                    {"strategy": "custom", "ds_min": 14.0, "ds_max": 15.5, "account": "hero", "output_format": "text"},
                ),
                expect_image=False,
                tool_name="recommend_by_ds_tiers",
            )
            assert "14.0" in md_custom or "当前 Rating" in md_custom
            md_auto, _ = _assert_dual_channel(
                await server.call_tool(
                    "recommend_by_ds_tiers",
                    {"strategy": "auto", "target_rating": 18000, "account": "hero", "output_format": "text"},
                ),
                expect_image=False,
                tool_name="recommend_by_ds_tiers",
            )
            assert "当前 Rating" in md_auto
        finally:
            await service.aclose()


@pytest.mark.asyncio
async def test_talent_tree_tool_offloads_radar_and_forwards_font_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from datetime import datetime, timezone

    import maimai_recommender_mcp.service as service_mod
    from maimai_recommender_mcp.schema import CanonicalChart, CanonicalScore, ChartNotes, PlayerSnapshot
    from maimai_recommender_mcp.viz.renderer import RenderResult

    calls: list[Any] = []
    real_to_thread = asyncio.to_thread

    async def spy_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    def stub_rasterize(self_or_svg: Any, *args: Any, **kwargs: Any) -> RenderResult:
        return RenderResult(data=b"<svg></svg>", mime_type="image/svg+xml", width=1440, height=920)

    monkeypatch.setattr(service_mod.asyncio, "to_thread", spy_to_thread)

    settings = Settings(
        data_dir=tmp_path / "radar_offload",
        diving_fish_username="alice",
        radar_font_path="/tmp/custom-cjk.ttf",
        auto_download_fonts=False,
    )
    service = RecommenderService(settings=settings)
    assert service.font_manager.radar_font_path == "/tmp/custom-cjk.ttf"
    monkeypatch.setattr(service.rasterizer, "rasterize_sync", stub_rasterize)
    try:
        service.store.upsert_charts(
            [
                CanonicalChart(
                    chart_uid="100:sd:3",
                    title="Starlight Slide",
                    chart_type="sd",
                    level_index=3,
                    ds=13.7,
                    notes=ChartNotes(tap=360, hold=40, slide=190, break_=30),
                    source_ids={"diving_fish": "100"},
                    fit_diff=13.45,
                    global_avg=99.6,
                    std_dev=0.7,
                    cnt=500,
                )
            ]
        )
        service.store.save_player_snapshot(
            PlayerSnapshot(
                account_key="diving_fish:alice",
                source="diving_fish",
                display_name="Alice",
                total_rating=308,
                b35_rating=308,
                b35_floor=308,
                scores=[
                    CanonicalScore(
                        chart_uid="100:sd:3",
                        achievement=100.55,
                        dx_score=1700,
                        official_rating=308,
                        source="diving_fish",
                        synced_at=datetime.now(timezone.utc),
                        is_b15=False,
                        in_b50=True,
                    )
                ],
                b35_uids=["100:sd:3"],
                is_full_records=False,
                synced_at=datetime.now(timezone.utc),
            )
        )

        # Avoid network cover fetch in this unit test by returning empty URIs.
        async def _no_covers(charts: Any) -> dict[str, str]:
            return {}

        monkeypatch.setattr(service, "_prefetch_cover_uris", _no_covers)

        server = create_server(service=service)
        res = await server.call_tool("get_player_talent_tree", {"account": "alice", "render_chart": True})
        assert not res.is_error
        assert stub_rasterize in calls
        assert isinstance(res.content[1], mt.ImageContent)
        assert res.content[1].mime_type == "image/svg+xml"
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_service_http_mode_blocks_qr_local_file_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    fake_maimai = types.ModuleType("maimai_py")
    fake_maimai.MaimaiClient = FakeClient  # type: ignore[attr-defined]
    fake_maimai.PlayerIdentifier = object  # type: ignore[attr-defined]
    fake_providers = types.ModuleType("maimai_py.providers")
    fake_providers.ArcadeProvider = type("FakeArcadeProvider", (), {})  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maimai_py", fake_maimai)
    monkeypatch.setitem(sys.modules, "maimai_py.providers", fake_providers)

    settings = Settings(
        data_dir=tmp_path / "http_qr_sec",
        mcp_transport="streamable-http",
        network_mode="direct",
    )
    service = RecommenderService(settings=settings)
    try:
        assert service.arcade_qr.allow_local_file is False
        with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
            mock.get("https://www.diving-fish.com/api/maimaidxprober/music_data").mock(
                return_value=httpx.Response(200, json=_build_fixture_songs())
            )
            mock.get("https://www.diving-fish.com/api/maimaidxprober/chart_stats").mock(
                return_value=httpx.Response(200, json=_build_fixture_stats())
            )
            mock.get("https://miruku.dxrating.net/api/v1/dxdata").mock(
                return_value=httpx.Response(200, json=_build_fixture_dxdata())
            )
            mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
                return_value=httpx.Response(200, json={"aliases": []})
            )
            with pytest.raises(ArcadeQrError, match="disabled"):
                await service.sync_player_data(provider="arcade_qr", qr_payload="/etc/passwd")
    finally:
        await service.aclose()


def test_sanitize_error_message_and_extended_domain_errors() -> None:
    raw = (
        "proxy=http://alice:s3cr3t@127.0.0.1:7890 "
        "Authorization: Bearer tok_abc123 "
        "Import-Token: imp_secret "
        "X-User-Token=usr_secret "
        "https://api.example.com/x?token=q_secret&ok=1 "
        "hash=0123456789abcdef0123456789abcdef "
        "qr=SGWCMAID2401011234567890ABCDEF"
    )
    sanitized = _sanitize_error_message(raw)
    for leaked in (
        "s3cr3t",
        "tok_abc123",
        "imp_secret",
        "usr_secret",
        "q_secret",
        "0123456789abcdef0123456789abcdef",
        "2401011234567890ABCDEF",
    ):
        assert leaked not in sanitized
    assert "***@127.0.0.1:7890" in sanitized
    assert "ok=1" in sanitized
    assert "SGWCMAID***" in sanitized

    # Regression tests for quoted dict/JSON headers, raw Authorization, token-only URLs, and @ in password.
    dict_hdr = (
        "headers={'Import-Token': 'imp_secret_123', 'X-User-Token': 'usr_secret_456', "
        "'Authorization': 'dev_secret_789'}"
    )
    sanitized_dict = _sanitize_error_message(dict_hdr)
    for leaked in ("imp_secret_123", "usr_secret_456", "dev_secret_789"):
        assert leaked not in sanitized_dict

    json_hdr = '{"Import-Token": "json_imp_1", "Authorization": "Bearer json_dev_2"}'
    sanitized_json = _sanitize_error_message(json_hdr)
    assert "json_imp_1" not in sanitized_json
    assert "json_dev_2" not in sanitized_json
    assert sanitized_json.endswith('"}')

    url_cases = _sanitize_error_message(
        "p1=http://tokonly_secret@127.0.0.1:7890 "
        "p2=http://user:p@ss@127.0.0.1:7890 "
        "ok=https://example.com/u?email=a@b.com"
    )
    assert "tokonly_secret" not in url_cases
    assert "p@ss" not in url_cases
    assert "p1=http://***@127.0.0.1:7890" in url_cases
    assert "p2=http://***@127.0.0.1:7890" in url_cases
    assert "email=a@b.com" in url_cases

    wrapped_ssl_conn = httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number")
    wrapped_ssl_conn.__cause__ = ssl.SSLError("WRONG_VERSION_NUMBER")
    for exc, expected in (
        (sqlite3.OperationalError("database is locked"), "OperationalError"),
        (ssl.SSLError("SSL: WRONG_VERSION_NUMBER"), "CUSTOM_CA_BUNDLE"),
        (wrapped_ssl_conn, "CUSTOM_CA_BUNDLE"),
        (KeyError("missing_field"), "missing_field"),
        (ArcadeQrError("http://u:pw@127.0.0.1:7890 failed"), "ARCADE_PROXY"),
    ):
        err = _to_tool_error(exc)
        assert isinstance(err, ToolError)
        assert expected in str(err)
        assert "pw@" not in str(err)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "method_name", "args"),
    [
        ("get_player_talent_tree", "get_player_talent_tree_async", {}),
        ("get_peer_b50_reference", "get_peer_b50_reference_async", {}),
        ("recommend_by_ds_tiers", "recommend_by_ds_tiers_async", {}),
        ("explain_chart_fit", "explain_chart_fit_async", {"song_query": "test"}),
        ("sync_player_data", "sync_player_data", {}),
        ("manage_peer_group", "manage_peer_group", {"action": "list"}),
        ("manage_blacklist", "manage_blacklist", {"action": "list"}),
        ("manage_playlists", "manage_playlists", {"action": "list"}),
    ],
)
async def test_all_tools_surface_sanitized_unexpected_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    method_name: str,
    args: dict[str, Any],
) -> None:
    settings = Settings(data_dir=tmp_path / f"err_{tool_name}")
    service = RecommenderService(settings=settings)
    try:
        async def _boom_async(*a: Any, **kw: Any) -> Any:
            raise RuntimeError("boom with http://user:secret@127.0.0.1:7890")

        def _boom_sync(*a: Any, **kw: Any) -> Any:
            raise RuntimeError("boom with http://user:secret@127.0.0.1:7890")

        is_async = method_name.endswith("_async") or method_name in ("sync_player_data", "manage_peer_group")
        monkeypatch.setattr(service, method_name, _boom_async if is_async else _boom_sync)

        server = create_server(service=service)
        with pytest.raises(ToolError) as exc_info:
            await server.call_tool(tool_name, args)

        assert not isinstance(exc_info.value, UnexpectedToolError)
        msg = str(exc_info.value)
        assert "RuntimeError" in msg
        assert "boom" in msg
        assert "secret" not in msg
        assert "***@127.0.0.1:7890" in msg
    finally:
        await service.aclose()


def test_streamable_http_unexpected_error_returns_is_error_with_cause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=tmp_path / "http_boom",
        mcp_transport="streamable-http",
        mcp_host="127.0.0.1",
        mcp_port=8765,
    )
    service = RecommenderService(settings=settings)

    def _boom(*a: Any, **kw: Any) -> Any:
        raise RuntimeError("boom with http://user:secret@127.0.0.1:7890")

    monkeypatch.setattr(service, "manage_blacklist", _boom)
    server = create_server(service=service)
    app = create_http_app(server, settings=settings)

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    }
    call_payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "manage_blacklist", "arguments": {"action": "list"}},
    }
    try:
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:
            r_init = client.post("/mcp", json=init_payload, headers=headers)
            assert r_init.status_code == 200
            session_id = r_init.headers.get("mcp-session-id")
            call_headers = dict(headers)
            if session_id:
                call_headers["mcp-session-id"] = session_id

            r_call = client.post("/mcp", json=call_payload, headers=call_headers)
            assert r_call.status_code == 200
            body_text = r_call.text
            assert '"isError":true' in body_text or '"isError": true' in body_text
            assert "RuntimeError" in body_text
            assert "boom" in body_text
            assert "secret" not in body_text
            assert "***@127.0.0.1:7890" in body_text
    finally:
        service.close()


@pytest.mark.asyncio
async def test_tool_error_and_mcp_error_pass_through_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(data_dir=tmp_path / "passthrough")
    service = RecommenderService(settings=settings)
    try:
        def _raise_tool(*a: Any, **kw: Any) -> Any:
            raise ToolError("custom explicit tool error")

        def _raise_mcp(*a: Any, **kw: Any) -> Any:
            raise MCPError(code=-32001, message="explicit mcp error")

        server = create_server(service=service)
        monkeypatch.setattr(service, "manage_blacklist", _raise_tool)
        with pytest.raises(ToolError, match="custom explicit tool error"):
            await server.call_tool("manage_blacklist", {"action": "list"})

        monkeypatch.setattr(service, "manage_blacklist", _raise_mcp)
        with pytest.raises(MCPError, match="explicit mcp error"):
            await server.call_tool("manage_blacklist", {"action": "list"})
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_core_tools_output_formats_structured_content_hierarchy_and_save(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "saved_posters"
    settings = Settings(
        data_dir=tmp_path / "batch_c",
        diving_fish_username="alice",
        default_provider="diving_fish",
        output_dir=output_dir,
        auto_download_fonts=False,
        network_mode="direct",
    )
    b50_payload = _mock_player_b50(
        "alice",
        sd=[
            {"song_id": 100, "title": "Starlight Slide", "type": "SD", "level_index": 3, "achievements": 100.55, "ds": 13.7},
            {"song_id": 101, "title": "Tap Fury", "type": "SD", "level_index": 3, "achievements": 99.60, "ds": 13.6},
            {"song_id": 102, "title": "Endurance Stream", "type": "SD", "level_index": 3, "achievements": 98.20, "ds": 13.7},
        ],
        dx=[
            {"song_id": 10103, "title": "DX Breeze", "type": "DX", "level_index": 3, "achievements": 100.32, "ds": 13.8},
            {"song_id": 10105, "title": "Patch Me Up", "type": "DX", "level_index": 3, "achievements": 99.85, "ds": 13.7},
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
        mock.get("https://maimai.lxns.net/api/v0/maimai/alias/list").mock(
            return_value=httpx.Response(200, json={"aliases": []})
        )
        mock.post("https://www.diving-fish.com/api/maimaidxprober/query/player").mock(
            return_value=httpx.Response(200, json=b50_payload)
        )
        mock.get(url__regex=r"https://assets2\.lxns\.net/maimai/jacket/.*").mock(
            return_value=httpx.Response(404)
        )
        mock.get(url__regex=r"https://www\.diving-fish\.com/covers/.*").mock(
            return_value=httpx.Response(404)
        )

        server = create_server(settings=settings)
        async with server._lowlevel_server.lifespan(server._lowlevel_server):
            await server.call_tool("sync_player_data", {"force_refresh_catalog": True})

            # F-07: B50-only notice hoisted to very top (before Rating), no duplicate bottom note.
            t_both_md, t_both_struct = _assert_dual_channel(
                await server.call_tool("get_player_talent_tree", {"account": "alice"}),
                expect_image=True,
                tool_name="get_player_talent_tree",
            )
            assert t_both_struct["is_full_records"] is False
            assert t_both_struct["output_format"] == "both"
            assert t_both_md.index("仅基于公开 B50") < t_both_md.index("**Rating：")
            assert "当前为 B50-only 模式" not in t_both_md
            assert "| 维度 |" in t_both_md

            t_img_md, t_img_struct = _assert_dual_channel(
                await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "output_format": "image", "save_to_file": True},
                ),
                expect_image=True,
                tool_name="get_player_talent_tree",
            )
            assert t_img_struct["output_format"] == "image"
            assert "仅基于公开 B50" in t_img_md
            assert "| 维度 |" not in t_img_md  # image mode eliminates redundant 7-row table
            saved_talent = Path(t_img_struct["saved_image_path"])
            assert saved_talent.parent == output_dir.resolve()
            assert saved_talent.is_file()

            t_txt_md, t_txt_struct = _assert_dual_channel(
                await server.call_tool(
                    "get_player_talent_tree",
                    {"account": "alice", "output_format": "text"},
                ),
                expect_image=False,
                tool_name="get_player_talent_tree",
            )
            assert t_txt_struct["output_format"] == "text"
            assert "| 维度 |" in t_txt_md
            assert t_txt_md.index("仅基于公开 B50") < t_txt_md.index("**Rating：")

            # Remaining 3 core tools in both, image (+save), and text modes.
            for tool_name, base_args in (
                ("recommend_by_ds_tiers", {"strategy": "custom", "ds_min": 13.6, "ds_max": 13.8, "pool": "all", "account": "alice"}),
                ("get_peer_b50_reference", {"target_rating_bucket": "14000-14500", "pool": "all", "top_n": 5, "account": "alice"}),
                ("explain_chart_fit", {"song_query": "Newcomer Jump", "difficulty": "master", "account": "alice"}),
            ):
                _both_md, both_struct = _assert_dual_channel(
                    await server.call_tool(tool_name, {**base_args, "output_format": "both"}),
                    expect_image=True,
                    tool_name=tool_name,
                )
                assert both_struct["saved_image_path"] is None

                img_md, img_struct = _assert_dual_channel(
                    await server.call_tool(tool_name, {**base_args, "output_format": "image", "save_to_file": True}),
                    expect_image=True,
                    tool_name=tool_name,
                )
                assert len(img_md.splitlines()) <= 5
                saved_path = Path(img_struct["saved_image_path"])
                assert saved_path.parent == output_dir.resolve()
                assert saved_path.is_file()

                _txt_md, txt_struct = _assert_dual_channel(
                    await server.call_tool(tool_name, {**base_args, "output_format": "text"}),
                    expect_image=False,
                    tool_name=tool_name,
                )
                assert txt_struct["output_format"] == "text"

            # Verify structuredContent carries chart_uid directly over streamable-http JSON-RPC.
            app = create_http_app(server, settings=settings)
            headers = {
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            }
            init_payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            }
            call_payload = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "explain_chart_fit",
                    "arguments": {"song_query": "Newcomer Jump", "difficulty": "master", "output_format": "both"},
                },
            }
            with TestClient(app, base_url="http://127.0.0.1:8765") as client:
                r_init = client.post("/mcp", json=init_payload, headers=headers)
                assert r_init.status_code == 200
                call_headers = dict(headers)
                if r_init.headers.get("mcp-session-id"):
                    call_headers["mcp-session-id"] = r_init.headers["mcp-session-id"]
                r_call = client.post("/mcp", json=call_payload, headers=call_headers)
                assert r_call.status_code == 200
                assert "structuredContent" in r_call.text
                assert "10104:dx:3" in r_call.text
                assert '"type":"image"' in r_call.text or '"type": "image"' in r_call.text
