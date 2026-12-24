"""MCPServer entrypoint for `maimai-recommender-mcp` (6 high-cohesion tools).

Uses `mcp.server.mcpserver.MCPServer` from the `mcp>=2.0` SDK (which replaced
v1's `FastMCP` class). Supports both `stdio` (default) and `streamable-http`
transports via `MCP_TRANSPORT` / `MCP_HOST` / `MCP_PORT`.
"""

from __future__ import annotations

import base64
from typing import Any, Literal

import mcp.types as mt
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from maimai_recommender_mcp.config import Settings, get_settings
from maimai_recommender_mcp.service import RecommenderService

SERVER_INSTRUCTIONS = (
    "maimai DX recommendation & analytics extension MCP server. "
    "Use `sync_player_data` first when local catalog or player scores are missing. "
    "Official `ds` is strictly used for real Rating math; `personal_diff` is strictly for ranking."
)


def create_server(
    service: RecommenderService | None = None,
    *,
    settings: Settings | None = None,
) -> MCPServer:
    """Construct and register the 6 `maimai-recommender-mcp` tools on an `MCPServer`."""
    resolved_settings = settings or (service.settings if service is not None else get_settings())
    active_service = service

    def _svc() -> RecommenderService:
        nonlocal active_service
        if active_service is None:
            active_service = RecommenderService(resolved_settings)
        return active_service

    server = MCPServer(
        name="maimai-recommender-mcp",
        title="maimai DX Recommender",
        description="6-axis talent tree, peer B50 reference, and per-0.1-ds tiered push recommender for maimai DX.",
        instructions=SERVER_INSTRUCTIONS,
        version="0.1.0",
    )

    @server.tool(
        name="get_player_talent_tree",
        description=(
            "Analyze the player's latest offline scores into a 6-axis universal talent tree, "
            "B35/B15 floor diagnostics, DXRating community tag biases, personal_diff offsets, "
            "and (by default) an attached circular radar chart image (PNG/SVG)."
        ),
    )
    async def get_player_talent_tree(
        account: str | None = None,
        render_chart: bool = True,
    ) -> list[mt.TextContent | mt.ImageContent]:
        try:
            text, _report, image_payload = _svc().get_player_talent_tree(
                account=account,
                render_chart=render_chart,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        content: list[mt.TextContent | mt.ImageContent] = [
            mt.TextContent(type="text", text=text),
        ]
        if image_payload is not None:
            img_bytes, mime_type = image_payload
            content.append(
                mt.ImageContent(
                    type="image",
                    data=base64.b64encode(img_bytes).decode("ascii"),
                    mime_type=mime_type,
                )
            )
        return content

    @server.tool(
        name="get_peer_b50_reference",
        description=(
            "Generate an independent high-frequency B35 + B15 reference list for a target "
            "500-rating bucket (fusing L2 public peer groups and L3 static snapshots, with "
            "zero-config L1 global popular fallback), annotated against the player's snapshot."
        ),
    )
    async def get_peer_b50_reference(
        target_rating_bucket: str | None = None,
        pool: Literal["all", "b15", "b35"] = "all",
        top_n: int = 20,
        account: str | None = None,
    ) -> str:
        try:
            text, _report = _svc().get_peer_b50_reference(
                target_rating_bucket=target_rating_bucket,
                pool=pool,
                top_n=top_n,
                account=account,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return text

    @server.tool(
        name="recommend_by_ds_tiers",
        description=(
            "Recommend push charts grouped into independent 0.1 official `ds` tiers using a "
            "two-stage pipeline (eligibility filter -> L1 high-rank recall -> personal_diff rerank). "
            "Supports `auto` humanized step-ladder planning from a target rating and `custom` ds bounds."
        ),
    )
    async def recommend_by_ds_tiers(
        strategy: Literal["auto", "custom"] = "auto",
        target_rating: int | None = None,
        aggression: Literal["conservative", "balanced", "aggressive"] = "balanced",
        ds_min: float | None = None,
        ds_max: float | None = None,
        pool: Literal["auto", "b15", "b35", "all"] = "auto",
        focus: Literal["all", "patch", "anti_weakness", "stretch"] = "all",
        per_tier_limit: int = 5,
        recall_size: int = 15,
        min_gain: int = 1,
        include_tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        account: str | None = None,
    ) -> str:
        try:
            text, _report = _svc().recommend_by_ds_tiers(
                strategy=strategy,
                target_rating=target_rating,
                aggression=aggression,
                ds_min=ds_min,
                ds_max=ds_max,
                pool=pool,
                focus=focus,
                per_tier_limit=per_tier_limit,
                recall_size=recall_size,
                min_gain=min_gain,
                include_tags=include_tags,
                exclude_tags=exclude_tags,
                account=account,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return text

    @server.tool(
        name="explain_chart_fit",
        description=(
            "Inspect a single chart's official `ds`, community `fit_diff`, personal `personal_diff`, "
            "personal dividend, matched 6-axis/tag impacts, and exact official SS+/SSS/SSS+ net gains."
        ),
    )
    async def explain_chart_fit(
        song_query: str,
        difficulty: str | int | None = None,
        account: str | None = None,
    ) -> str:
        try:
            text, _report = _svc().explain_chart_fit(
                song_query=song_query,
                difficulty=difficulty,
                account=account,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return text

    @server.tool(
        name="sync_player_data",
        description=(
            "Sync latest player scores from Diving-Fish, LXNS, or CN arcade `SGWCMAID` QR code "
            "into local offline SQLite storage, refreshing the Diving-Fish + DXRating catalog cache "
            "when stale or when `force_refresh_catalog=True`."
        ),
    )
    async def sync_player_data(
        provider: Literal["diving_fish", "lxns", "arcade_qr"] | None = None,
        account: str | None = None,
        qr_payload: str | None = None,
        force_refresh_catalog: bool = False,
    ) -> str:
        try:
            text, _summary = await _svc().sync_player_data(
                provider=provider,
                account=account,
                qr_payload=qr_payload,
                force_refresh_catalog=force_refresh_catalog,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return text

    @server.tool(
        name="manage_user_prefs",
        description=(
            "Manage L2 public peer group (`add_peer`, `remove_peer`, `refresh_peers`), "
            "chart/tag blacklists (`block_chart`, `unblock_chart`, `block_tag`, `unblock_tag`), "
            "and arcade push playlists (`save_playlist`, `update_playlist_status`, `delete_playlist`, `list`)."
        ),
    )
    async def manage_user_prefs(
        action: str,
        payload: dict[str, Any] | None = None,
        account: str | None = None,
    ) -> str:
        try:
            text, _result = await _svc().manage_user_prefs(
                action=action,
                payload=payload,
                account=account,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return text

    return server


mcp = create_server()


def main() -> None:
    """CLI entrypoint respecting `MCP_TRANSPORT`, `MCP_HOST`, and `MCP_PORT`."""
    settings = get_settings()
    if settings.mcp_transport == "streamable-http":
        import asyncio

        asyncio.run(
            mcp.run_streamable_http_async(
                host=settings.mcp_host,
                port=settings.mcp_port,
            )
        )
    else:
        mcp.run(transport="stdio")


__all__ = ["create_server", "main", "mcp"]


if __name__ == "__main__":
    main()
