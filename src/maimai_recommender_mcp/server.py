"""MCPServer entrypoint for `maimai-recommender-mcp` (8 strongly-typed tools).

Uses `mcp.server.mcpserver.MCPServer` from the `mcp>=2.0` SDK (which replaced
v1's `FastMCP` class). Supports both `stdio` (default) and `streamable-http`
transports via `MCP_TRANSPORT` / `MCP_HOST` / `MCP_PORT` / `MCP_AUTH_TOKEN`.
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import logging
import sqlite3
import ssl
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import httpx
import mcp.types as mt
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import ToolAnnotations
from pydantic import Field

from maimai_recommender_mcp.adapters.arcade_qr import ArcadeDependencyError, ArcadeQrError
from maimai_recommender_mcp.adapters.diving_fish import DivingFishError
from maimai_recommender_mcp.adapters.dxrating import DXRatingError
from maimai_recommender_mcp.adapters.lxns import LxnsError
from maimai_recommender_mcp.config import Settings, get_settings
from maimai_recommender_mcp.data.rating import MAX_DS, MAX_TARGET_RATING
from maimai_recommender_mcp.net.router import SmartHttpRouter, sanitize_error_message
from maimai_recommender_mcp.service import RecommenderService
from maimai_recommender_mcp.viz.renderer import RenderResult

logger = logging.getLogger(__name__)

CANONICAL_DXRATING_TAGS = (
    "错位、转圈、绝赞段、扫键、散打、交互、反手、一笔画、水、诈称谱、"
    "星星谱、键盘谱、底力谱、跳拍、纵连、爆发、拆弹、体力谱、高物量、定拍、大位移"
)

SERVER_INSTRUCTIONS = (
    "maimai DX recommendation & analytics extension MCP server. "
    "Use `sync_player_data` first when local catalog or player scores are missing. "
    "Official `ds` is strictly used for real Rating math; `personal_diff` is strictly for ranking. "
    "The 4 core analytics tools return standard MCP `structuredContent` alongside optional visual poster "
    "images (`output_format`: 'both' | 'image' | 'text', default 'both'). "
    "Chart entries include `chart_uid` (e.g. `11877:dx:3`) which can be passed directly to "
    "`manage_blacklist` and `manage_playlists`."
)

_READ_ONLY_LOCAL = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_SYNC_EXTERNAL = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
_MUTATE_LOCAL = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_MUTATE_PLAYLISTS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)

_DOMAIN_ERRORS = (
    ValueError,
    ArcadeDependencyError,
    ArcadeQrError,
    DivingFishError,
    DXRatingError,
    LxnsError,
    httpx.HTTPError,
    ssl.SSLError,
    sqlite3.Error,
    KeyError,
    OSError,
)

def _sanitize_error_message(msg: str) -> str:
    """Redact credentials, tokens, proxy passwords, and long secret strings from error text."""
    return sanitize_error_message(msg)


def _has_ssl_cause(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLError):
            return True
        cur = cur.__cause__ or cur.__context__
    msg = str(exc).lower()
    return "ssl:" in msg or "wrong_version_number" in msg or "certificate verify failed" in msg


def _to_tool_error(exc: Exception) -> ToolError:
    """Convert expected domain, adapter, network, and filesystem errors into actionable `ToolError`s."""
    detail = _sanitize_error_message(str(exc))
    if isinstance(exc, ValueError):
        return ToolError(detail)
    if isinstance(exc, ArcadeDependencyError):
        return ToolError(
            f"国服二维码同步缺少可选依赖：{detail}。"
            "请运行 `uv sync --extra qr`（已内置 `maimai-py` 与 `opencv-python-headless`）。"
        )
    if isinstance(exc, ArcadeQrError):
        return ToolError(
            f"国服机台二维码同步失败：{detail}。"
            "请确认传入的是有效的 `SGWCMAID...` 登录码（或清晰的二维码图片路径/base64），"
            "且二维码尚未过期；若云主机 IP 被华立拦截，请配置 `ARCADE_PROXY` 后重试。"
        )
    if isinstance(exc, DivingFishError):
        return ToolError(
            f"水鱼查分器（Diving-Fish）请求失败：{detail}。"
            "请检查用户名、隐私设置或 `DIVING_FISH_IMPORT_TOKEN` 配置后重试。"
        )
    if isinstance(exc, DXRatingError):
        return ToolError(
            f"DXRating 社区标签接口失败：{detail}。"
            "请检查网络连接稍后重试；已有本地缓存时仍可继续离线分析。"
        )
    if isinstance(exc, LxnsError):
        return ToolError(
            f"落雪查分器（LXNS）请求失败：{detail}。"
            "请检查 `LXNS_FRIEND_CODE` / `LXNS_API_TOKEN` 配置与账号隐私设置后重试。"
        )
    if isinstance(exc, httpx.TimeoutException):
        return ToolError(
            f"外部接口请求超时：{detail}。请检查网络状况后稍后重试。"
        )
    if isinstance(exc, ssl.SSLError) or (
        isinstance(exc, httpx.ConnectError) and _has_ssl_cause(exc)
    ):
        return ToolError(
            f"SSL/TLS 证书或握手失败：{detail}。"
            "请检查系统证书或配置 `CUSTOM_CA_BUNDLE` / `SSL_CERT_FILE` / `OVERSEAS_PROXY`。"
        )
    if isinstance(exc, httpx.HTTPError):
        return ToolError(
            f"外部接口网络错误：{detail}。请检查网络连接或稍后重试。"
        )
    if isinstance(exc, sqlite3.Error):
        return ToolError(
            f"本地数据库访问失败 ({type(exc).__name__})：{detail}。请检查 `DATA_DIR` 权限与磁盘空间。"
        )
    if isinstance(exc, KeyError):
        return ToolError(
            f"数据字段缺失 ({type(exc).__name__})：{detail}。请尝试重新同步数据后重试。"
        )
    if isinstance(exc, OSError):
        return ToolError(
            f"本地文件或存储读写失败：{detail}。请检查路径是否存在以及 `DATA_DIR` 的读写权限。"
        )
    return ToolError(detail)


def _handle_tool_error(tool_name: str, exc: Exception) -> ToolError:
    """Convert any tool exception into a sanitized `ToolError` so root causes are never swallowed."""
    if isinstance(exc, _DOMAIN_ERRORS):
        return _to_tool_error(exc)
    logger.exception("Unhandled error in tool %s", tool_name)
    detail = _sanitize_error_message(str(exc))
    return ToolError(f"工具执行失败 ({type(exc).__name__}): {detail}")


def _build_call_tool_result(
    text: str,
    structured: dict[str, Any],
    render_result: RenderResult | None,
) -> mt.CallToolResult:
    """Build a standard MCP `CallToolResult` carrying both content blocks and `structuredContent`."""
    content: list[mt.ContentBlock] = [mt.TextContent(type="text", text=text)]
    if render_result is not None:
        content.append(
            mt.ImageContent(
                type="image",
                data=base64.b64encode(render_result.data).decode("ascii"),
                mime_type=render_result.mime_type,
            )
        )
    return mt.CallToolResult(content=content, structured_content=structured)


@dataclass
class AppContext:
    """Lifecycle-managed runtime resources shared by all MCP tool handlers."""

    service: RecommenderService
    router: SmartHttpRouter | None = None
    owns_resources: bool = False


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


class BearerAuthMiddleware:
    """Constant-time Bearer token ASGI middleware for `streamable-http`."""

    def __init__(self, app: Callable[..., Any], *, token: str) -> None:
        self.app = app
        self._expected = token.encode("utf-8")

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Any],
        send: Callable[..., Any],
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        auth_value: bytes = b""
        for key, value in scope.get("headers") or ():
            if key.lower() == b"authorization":
                auth_value = value
                break

        authorized = False
        if auth_value:
            try:
                scheme, _, credential = auth_value.decode("latin-1").partition(" ")
            except UnicodeDecodeError:
                scheme, credential = "", ""
            if scheme.lower() == "bearer" and credential.strip():
                authorized = hmac.compare_digest(
                    credential.strip().encode("utf-8"),
                    self._expected,
                )

        if not authorized:
            body = json.dumps(
                {
                    "error": "Unauthorized",
                    "detail": "Missing or invalid Bearer token.",
                }
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b"Bearer"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)


def create_server(
    service: RecommenderService | None = None,
    *,
    settings: Settings | None = None,
) -> MCPServer[AppContext]:
    """Construct and register the 8 `maimai-recommender-mcp` tools on an `MCPServer`."""
    resolved_settings = settings or (service.settings if service is not None else get_settings())
    active_ctx: AppContext | None = (
        AppContext(service=service, router=service.router, owns_resources=False)
        if service is not None
        else None
    )

    @asynccontextmanager
    async def app_lifespan(_srv: MCPServer[AppContext]) -> AsyncIterator[AppContext]:
        nonlocal active_ctx
        if service is not None:
            ctx = AppContext(service=service, router=service.router, owns_resources=False)
            active_ctx = ctx
            try:
                yield ctx
            finally:
                active_ctx = None
            return

        router = SmartHttpRouter.from_settings(resolved_settings)
        managed_service = RecommenderService(resolved_settings, router=router)
        ctx = AppContext(
            service=managed_service,
            router=router,
            owns_resources=True,
        )
        active_ctx = ctx
        try:
            yield ctx
        finally:
            active_ctx = None
            await managed_service.aclose()
            await router.aclose()

    def _svc() -> RecommenderService:
        nonlocal active_ctx
        if active_ctx is None:
            # Fallback for direct `server.call_tool(...)` calls outside an active lifespan.
            router = SmartHttpRouter.from_settings(resolved_settings)
            lazy_service = RecommenderService(resolved_settings, router=router)
            active_ctx = AppContext(
                service=lazy_service,
                router=router,
                owns_resources=True,
            )
        return active_ctx.service

    server = MCPServer(
        name="maimai-recommender-mcp",
        title="maimai DX Recommender",
        description=(
            "7-axis talent tree, peer B50 reference, and per-0.1-ds tiered push "
            "recommender for maimai DX."
        ),
        instructions=SERVER_INSTRUCTIONS,
        version="0.2.0",
        lifespan=app_lifespan,
    )

    @server.tool(
        name="get_player_talent_tree",
        description=(
            "Analyze the player's latest offline scores into a 7-axis universal talent tree, "
            "B35/B15 floor diagnostics, DXRating community tag biases, personal_diff offsets, "
            "top 3 representative charts, compact `structuredContent`, and an optional `circle`-theme "
            "poster image (`output_format`: 'both' | 'image' | 'text')."
        ),
        annotations=_READ_ONLY_LOCAL,
        structured_output=False,
    )
    async def get_player_talent_tree(
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional account identifier (e.g. 'alice', 'diving_fish:alice', or 'lxns:123456789'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
        output_format: Annotated[
            Literal["image", "text", "both"] | None,
            Field(
                description=(
                    "Output mode: 'both' (poster image + markdown), 'image' (poster + concise summary), "
                    "or 'text' (markdown only). Omit to use DEFAULT_OUTPUT_FORMAT (default 'both')."
                )
            ),
        ] = None,
        render_chart: Annotated[
            bool | None,
            Field(
                description=(
                    "Legacy toggle kept for backward compatibility: setting false with no output_format "
                    "selects 'text' mode."
                )
            ),
        ] = None,
        save_to_file: Annotated[
            bool,
            Field(description="When true and rendering an image, save the poster file to OUTPUT_DIR (or DATA_DIR/renders)."),
        ] = False,
    ) -> mt.CallToolResult:
        try:
            text, structured, render_result = await _svc().get_player_talent_tree_async(
                account=account,
                output_format=output_format,
                render_chart=render_chart,
                save_to_file=save_to_file,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("get_player_talent_tree", exc) from exc
        return _build_call_tool_result(text, structured, render_result)

    @server.tool(
        name="get_peer_b50_reference",
        description=(
            "Generate an independent high-frequency B35 + B15 reference list for a target "
            "500-rating bucket (fusing L2 public peer groups and L3 static snapshots, with "
            "zero-config L1 global popular fallback), annotated against the player's snapshot. "
            "Returns compact `structuredContent` (including `chart_uid`) and an optional dual-grid "
            "`circle`-theme poster image."
        ),
        annotations=_READ_ONLY_LOCAL,
        structured_output=False,
    )
    async def get_peer_b50_reference(
        target_rating_bucket: Annotated[
            str | None,
            Field(
                description=(
                    "Target 500-rating bracket string formatted as 'LOW-HIGH' (e.g. '14000-14500'), "
                    "or a single rating number / 'auto'. Omit to derive from the player's current rating."
                )
            ),
        ] = None,
        pool: Annotated[
            Literal["all", "b15", "b35"],
            Field(description="Chart pool filter: 'all' (B35+B15), 'b15' (new version), or 'b35' (old versions)."),
        ] = "all",
        top_n: Annotated[
            int,
            Field(description="Maximum entries to return per pool.", ge=1, le=50),
        ] = 20,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional account identifier (e.g. 'alice', 'diving_fish:alice', or 'lxns:123456789'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
        output_format: Annotated[
            Literal["image", "text", "both"] | None,
            Field(
                description=(
                    "Output mode: 'both' (poster image + markdown), 'image' (poster + concise summary), "
                    "or 'text' (markdown only). Omit to use DEFAULT_OUTPUT_FORMAT (default 'both')."
                )
            ),
        ] = None,
        save_to_file: Annotated[
            bool,
            Field(description="When true and rendering an image, save the poster file to OUTPUT_DIR (or DATA_DIR/renders)."),
        ] = False,
    ) -> mt.CallToolResult:
        try:
            text, structured, render_result = await _svc().get_peer_b50_reference_async(
                target_rating_bucket=target_rating_bucket,
                pool=pool,
                top_n=top_n,
                account=account,
                output_format=output_format,
                save_to_file=save_to_file,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("get_peer_b50_reference", exc) from exc
        return _build_call_tool_result(text, structured, render_result)

    @server.tool(
        name="recommend_by_ds_tiers",
        description=(
            "Recommend push charts grouped into independent 0.1 official `ds` tiers using a "
            "two-stage pipeline (eligibility filter -> L1 high-rank recall -> personal_diff rerank). "
            "Supports `auto` humanized step-ladder planning from a target rating and `custom` ds bounds. "
            "Returns compact `structuredContent` (including `chart_uid`) and an optional `circle`-theme "
            "tiered poster image."
        ),
        annotations=_READ_ONLY_LOCAL,
        structured_output=False,
    )
    async def recommend_by_ds_tiers(
        strategy: Annotated[
            Literal["auto", "custom"],
            Field(
                description=(
                    "'auto' builds a humanized step-ladder ds range from the player's rating/target_rating; "
                    "'custom' uses explicit ds_min/ds_max bounds."
                )
            ),
        ] = "auto",
        target_rating: Annotated[
            int | None,
            Field(
                description="Target Rating for 'auto' step-ladder planning (e.g. 15000). Omit for next 500-rating milestone.",
                ge=1000,
                le=MAX_TARGET_RATING,
            ),
        ] = None,
        aggression: Annotated[
            Literal["conservative", "balanced", "aggressive"],
            Field(description="Step-ladder stretch aggressiveness for 'auto' strategy."),
        ] = "balanced",
        ds_min: Annotated[
            float | None,
            Field(description="Lower official chart constant (`ds`) bound for 'custom' strategy.", ge=1.0, le=MAX_DS),
        ] = None,
        ds_max: Annotated[
            float | None,
            Field(description="Upper official chart constant (`ds`) bound for 'custom' strategy.", ge=1.0, le=MAX_DS),
        ] = None,
        pool: Annotated[
            Literal["auto", "b15", "b35", "all"],
            Field(description="Chart pool filter: 'auto', 'b15' (new version), 'b35' (old versions), or 'all'."),
        ] = "auto",
        focus: Annotated[
            Literal["all", "patch", "anti_weakness", "stretch"],
            Field(
                description=(
                    "Recommendation focus: 'all' (general push), 'patch' (99.0%-100.4999% quick upgrades), "
                    "'anti_weakness' (friendly charts targeting weaknesses), or 'stretch' (+0.3 ds push)."
                )
            ),
        ] = "all",
        per_tier_limit: Annotated[
            int,
            Field(description="Maximum charts returned per 0.1 `ds` tier.", ge=1, le=20),
        ] = 5,
        recall_size: Annotated[
            int,
            Field(description="Stage-1 L1 high-rank recall pool size per 0.1 `ds` tier before personal rerank.", ge=1, le=50),
        ] = 15,
        min_gain: Annotated[
            int,
            Field(description="Minimum net official Rating gain required to include a chart.", ge=0, le=100),
        ] = 1,
        include_tags: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Only include charts having at least one of these DXRating zh-Hans tags. "
                    f"Call `manage_blacklist(action='list')` for live local DB tags (fallback hint: {CANONICAL_DXRATING_TAGS})."
                )
            ),
        ] = None,
        exclude_tags: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Exclude charts having any of these DXRating zh-Hans tags. "
                    f"Call `manage_blacklist(action='list')` for live local DB tags (fallback hint: {CANONICAL_DXRATING_TAGS})."
                )
            ),
        ] = None,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional account identifier (e.g. 'alice', 'diving_fish:alice', or 'lxns:123456789'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
        output_format: Annotated[
            Literal["image", "text", "both"] | None,
            Field(
                description=(
                    "Output mode: 'both' (poster image + markdown), 'image' (poster + concise summary), "
                    "or 'text' (markdown only). Omit to use DEFAULT_OUTPUT_FORMAT (default 'both')."
                )
            ),
        ] = None,
        max_tiers: Annotated[
            int,
            Field(description="Maximum number of 0.1 `ds` tiers drawn on the visual poster image.", ge=1, le=10),
        ] = 5,
        save_to_file: Annotated[
            bool,
            Field(description="When true and rendering an image, save the poster file to OUTPUT_DIR (or DATA_DIR/renders)."),
        ] = False,
    ) -> mt.CallToolResult:
        try:
            text, structured, render_result = await _svc().recommend_by_ds_tiers_async(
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
                output_format=output_format,
                max_tiers=max_tiers,
                save_to_file=save_to_file,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("recommend_by_ds_tiers", exc) from exc
        return _build_call_tool_result(text, structured, render_result)

    @server.tool(
        name="explain_chart_fit",
        description=(
            "Inspect a single chart's official `ds`, community `fit_diff`, personal `personal_diff`, "
            "personal dividend, matched 7-axis/tag impacts, and exact official SS+/SSS/SSS+ net gains. "
            "Returns compact `structuredContent` (including `chart_uid`) and an optional shareable "
            "`circle`-theme chart-fit card image."
        ),
        annotations=_READ_ONLY_LOCAL,
        structured_output=False,
    )
    async def explain_chart_fit(
        song_query: Annotated[
            str,
            Field(description="Song title, DXRating alias, chart_uid (e.g. '11877:dx:3'), or source song ID."),
        ],
        difficulty: Annotated[
            str | int | None,
            Field(
                description=(
                    "Optional difficulty selector: integer 0-4, English name "
                    "('basic'/'advanced'/'expert'/'master'/'remaster'), or Chinese color ('绿'/'黄'/'红'/'紫'/'白')."
                )
            ),
        ] = None,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional account identifier (e.g. 'alice', 'diving_fish:alice', or 'lxns:123456789'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
        output_format: Annotated[
            Literal["image", "text", "both"] | None,
            Field(
                description=(
                    "Output mode: 'both' (poster image + markdown), 'image' (poster + concise summary), "
                    "or 'text' (markdown only). Omit to use DEFAULT_OUTPUT_FORMAT (default 'both')."
                )
            ),
        ] = None,
        save_to_file: Annotated[
            bool,
            Field(description="When true and rendering an image, save the poster file to OUTPUT_DIR (or DATA_DIR/renders)."),
        ] = False,
    ) -> mt.CallToolResult:
        try:
            text, structured, render_result = await _svc().explain_chart_fit_async(
                song_query=song_query,
                difficulty=difficulty,
                account=account,
                output_format=output_format,
                save_to_file=save_to_file,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("explain_chart_fit", exc) from exc
        return _build_call_tool_result(text, structured, render_result)

    @server.tool(
        name="sync_player_data",
        description=(
            "Sync latest player scores from Diving-Fish, LXNS, or CN arcade `SGWCMAID` QR code "
            "into local offline SQLite storage, refreshing the Diving-Fish + DXRating catalog cache "
            "when stale or when `force_refresh_catalog=True`."
        ),
        annotations=_SYNC_EXTERNAL,
        structured_output=False,
    )
    async def sync_player_data(
        provider: Annotated[
            Literal["diving_fish", "lxns", "arcade_qr"] | None,
            Field(
                description=(
                    "Score source provider: 'diving_fish', 'lxns', or 'arcade_qr'. "
                    "Omit to auto-select 'arcade_qr' when qr_payload is given, otherwise DEFAULT_PROVIDER."
                )
            ),
        ] = None,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional target username (Diving-Fish) or friend code (LXNS). "
                    "Omit to sync the configured default account."
                )
            ),
        ] = None,
        qr_payload: Annotated[
            str | None,
            Field(
                description=(
                    "CN arcade login QR input for `arcade_qr`: raw `SGWCMAID...` code string, "
                    "local QR image file path, or base64-encoded image data."
                )
            ),
        ] = None,
        force_refresh_catalog: Annotated[
            bool,
            Field(description="Force re-fetching song catalog, chart_stats, and DXRating tags even if cache is fresh."),
        ] = False,
    ) -> str:
        try:
            text, _summary = await _svc().sync_player_data(
                provider=provider,
                account=account,
                qr_payload=qr_payload,
                force_refresh_catalog=force_refresh_catalog,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("sync_player_data", exc) from exc
        return text

    @server.tool(
        name="manage_peer_group",
        description=(
            "Manage L2 public peer group accounts used by `get_peer_b50_reference` and `recommend_by_ds_tiers`. "
            "Supports `list`, `add`, `remove`, and `refresh` actions."
        ),
        annotations=_SYNC_EXTERNAL,
        structured_output=False,
    )
    async def manage_peer_group(
        action: Annotated[
            Literal["list", "add", "remove", "refresh"],
            Field(description="Operation: 'list' all peers, 'add' a peer, 'remove' a peer, or 'refresh' cached B50 scores."),
        ],
        account: Annotated[
            str | None,
            Field(description="Peer's Diving-Fish username or LXNS friend code (required for 'add'; optional fallback for 'remove'/'refresh')."),
        ] = None,
        provider: Annotated[
            Literal["diving_fish", "lxns"],
            Field(description="Peer's score provider: 'diving_fish' or 'lxns'."),
        ] = "diving_fish",
        peer_id: Annotated[
            str | None,
            Field(description="Canonical peer ID formatted as '<provider>:<account>' (e.g. 'diving_fish:bob')."),
        ] = None,
        note: Annotated[
            str | None,
            Field(description="Optional display note when adding a peer (e.g. 'guild mate')."),
        ] = None,
        refresh_after_add: Annotated[
            bool,
            Field(description="If true and action='add', immediately fetch the peer's public B50 from the network."),
        ] = False,
    ) -> str:
        try:
            text, _result = await _svc().manage_peer_group(
                action=action,
                account=account,
                provider=provider,
                peer_id=peer_id,
                note=note,
                refresh_after_add=refresh_after_add,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("manage_peer_group", exc) from exc
        return text

    @server.tool(
        name="manage_blacklist",
        description=(
            "Manage per-account blocked charts and DXRating tags excluded from recommendations. "
            "Supports `list` (also returns live synced available tags from the local DB), "
            "`block_chart`, `unblock_chart`, `block_tag`, and `unblock_tag`."
        ),
        annotations=_MUTATE_LOCAL,
        structured_output=False,
    )
    async def manage_blacklist(
        action: Annotated[
            Literal["list", "block_chart", "unblock_chart", "block_tag", "unblock_tag"],
            Field(description="Blacklist operation to perform."),
        ],
        chart_uids: Annotated[
            list[str] | None,
            Field(description="List of canonical chart UIDs (e.g. ['11877:dx:3']) for 'block_chart'/'unblock_chart'."),
        ] = None,
        song_query: Annotated[
            str | None,
            Field(description="Optional song title/alias to resolve into a chart_uid for 'block_chart'/'unblock_chart'."),
        ] = None,
        difficulty: Annotated[
            str | int | None,
            Field(
                description=(
                    "Optional difficulty selector used with `song_query`: integer 0-4, English name "
                    "('basic'/'advanced'/'expert'/'master'/'remaster'), or Chinese color ('绿'/'黄'/'红'/'紫'/'白')."
                )
            ),
        ] = None,
        tags: Annotated[
            list[str] | None,
            Field(
                description=(
                    "DXRating zh-Hans tags for 'block_tag'/'unblock_tag'. "
                    f"Call `manage_blacklist(action='list')` for live local DB tags (fallback hint: {CANONICAL_DXRATING_TAGS})."
                )
            ),
        ] = None,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional player account identifier (e.g. 'alice' or 'diving_fish:alice'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
    ) -> str:
        try:
            text, _result = _svc().manage_blacklist(
                action=action,
                chart_uids=chart_uids,
                song_query=song_query,
                difficulty=difficulty,
                tags=tags,
                account=account,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("manage_blacklist", exc) from exc
        return text

    @server.tool(
        name="manage_playlists",
        description=(
            "Manage saved arcade push playlists and per-chart completion checklists. "
            "Supports `list`, `save`, `update_status`, and `delete`."
        ),
        annotations=_MUTATE_PLAYLISTS,
        structured_output=False,
    )
    async def manage_playlists(
        action: Annotated[
            Literal["list", "save", "update_status", "delete"],
            Field(description="Playlist operation to perform ('delete' permanently removes the playlist)."),
        ],
        playlist_id: Annotated[
            str | None,
            Field(description="Playlist ID (optional custom ID for 'save'; required for 'update_status' and 'delete')."),
        ] = None,
        name: Annotated[
            str | None,
            Field(description="Playlist display name (required for 'save')."),
        ] = None,
        chart_uids: Annotated[
            list[str] | None,
            Field(description="List of canonical chart UIDs (e.g. ['10103:dx:3', '10104:dx:3']) to store on 'save'."),
        ] = None,
        chart_uid: Annotated[
            str | None,
            Field(description="Single canonical chart UID (e.g. '10104:dx:3') to update with `status`."),
        ] = None,
        status: Annotated[
            str | None,
            Field(description="Completion status for `chart_uid` (e.g. 'todo', 'done', 'skipped')."),
        ] = None,
        statuses: Annotated[
            dict[str, str] | None,
            Field(description="Mapping of chart_uid -> status for batch status updates on 'update_status' or 'save'."),
        ] = None,
        account: Annotated[
            str | None,
            Field(
                description=(
                    "Optional player account identifier (e.g. 'alice' or 'diving_fish:alice'). "
                    "Omit to use the configured default account."
                )
            ),
        ] = None,
    ) -> str:
        try:
            text, _result = _svc().manage_playlists(
                action=action,
                playlist_id=playlist_id,
                name=name,
                chart_uids=chart_uids,
                chart_uid=chart_uid,
                status=status,
                statuses=statuses,
                account=account,
            )
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise _handle_tool_error("manage_playlists", exc) from exc
        return text

    return server


def create_http_app(
    server: MCPServer[Any] | None = None,
    *,
    settings: Settings | None = None,
    **kwargs: Any,
) -> Callable[..., Any]:
    """Build the StreamableHTTP ASGI app, optionally protected by Bearer token auth."""
    resolved_settings = settings or get_settings()
    target_server = server or mcp
    host = kwargs.pop("host", resolved_settings.mcp_host)
    app: Callable[..., Any] = target_server.streamable_http_app(host=host, **kwargs)

    if resolved_settings.mcp_auth_token:
        logger.info("Enabling Bearer token authentication for streamable-http transport.")
        return BearerAuthMiddleware(app, token=resolved_settings.mcp_auth_token)

    if not _is_loopback_host(host):
        logger.warning(
            "streamable-http server is binding to non-loopback host '%s' WITHOUT MCP_AUTH_TOKEN! "
            "Set MCP_AUTH_TOKEN in your environment to require Bearer authentication.",
            host,
        )
    return app


mcp = create_server()


def main() -> None:
    """CLI entrypoint respecting `MCP_TRANSPORT`, `MCP_HOST`, `MCP_PORT`, and `MCP_AUTH_TOKEN`."""
    settings = get_settings()
    if settings.mcp_transport == "streamable-http":
        import uvicorn

        app = create_http_app(mcp, settings=settings)
        uvicorn.run(
            app,
            host=settings.mcp_host,
            port=settings.mcp_port,
        )
    else:
        mcp.run(transport="stdio")


__all__ = [
    "AppContext",
    "BearerAuthMiddleware",
    "CANONICAL_DXRATING_TAGS",
    "create_http_app",
    "create_server",
    "main",
    "mcp",
]


if __name__ == "__main__":
    main()
