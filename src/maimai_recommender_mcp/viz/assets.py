"""Visual asset management: song jacket cover cache and CJK font manager.

Implements F-06:
- DX cover ID normalization (`11663 -> 1663` for DX charts in `10000..99999`).
- 4-source cover fallback chain (optional custom mirrors -> LXNS -> Diving-Fish full
  5-digit -> Diving-Fish base 5-digit -> DXRating overseas `.jpg` fallback).
- Permanent `192x192` PNG thumbnail disk cache under `{data_dir}/assets/covers/`.
- Persistent SQLite negative cache (`404`/`410` only, 12h default TTL) so missing
  new-song covers are never hammered repeatedly, while transient 5xx/timeouts retry.
- `FontManager` resolving explicit config paths -> cached downloaded fonts -> system
  CJK fonts (`fc-match` + known paths) -> verified SIL OFL 1.1 Noto Sans CJK SC
  Regular + Bold auto-download (atomic rename via `SmartHttpRouter`).
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import re
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

from maimai_recommender_mcp.net.router import (
    DEFAULT_DOMESTIC_DOMAINS,
    RouteKind,
    SmartHttpRouter,
)
from maimai_recommender_mcp.schema import CanonicalChart

if TYPE_CHECKING:
    from maimai_recommender_mcp.data.store import SQLiteStore

logger = logging.getLogger(__name__)

DEFAULT_COVER_THUMB_SIZE = 192
DEFAULT_NEGATIVE_TTL_SEC = 43200  # 12 hours
DEFAULT_POSITIVE_TTL_SEC = 365 * 86400
DEFAULT_COVER_CONCURRENCY = 8

LXNS_JACKET_URL_TEMPLATE = "https://assets2.lxns.net/maimai/jacket/{base_id}.png"
DIVING_FISH_COVER_URL_TEMPLATE = "https://www.diving-fish.com/covers/{id_5}.png"
DXRATING_COVER_URL_TEMPLATE = "https://shama.dxrating.net/images/cover/v2/{filename}"

SUPPORTED_FONT_EXTENSIONS: frozenset[str] = frozenset({".ttf", ".otf", ".ttc"})
KNOWN_IMAGE_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")
FONT_MAGIC_PREFIXES: tuple[bytes, ...] = (b"OTTO", b"\x00\x01\x00\x00", b"ttcf", b"true")

_UNSAFE_FILE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")

SYSTEM_CJK_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
    "/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Bold.otf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/droid/DroidSansFallbackFull.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
)


@dataclass(frozen=True)
class FontDownloadSpec:
    """Verified open-source font asset and its ordered mirror URLs."""

    filename: str
    urls: tuple[tuple[str, RouteKind], ...]


# SIL OFL 1.1 static OTFs (live-verified HTTP 200 and crisp SC + JP rendering in resvg-py).
DEFAULT_FONT_SOURCES: tuple[FontDownloadSpec, ...] = (
    FontDownloadSpec(
        filename="NotoSansCJKsc-Regular.otf",
        urls=(
            (
                "https://cdn.jsdelivr.net/gh/notofonts/noto-cjk@main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf",
                "overseas",
            ),
            (
                "https://raw.githubusercontent.com/notofonts/noto-cjk/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf",
                "overseas",
            ),
        ),
    ),
    FontDownloadSpec(
        filename="NotoSansCJKsc-Bold.otf",
        urls=(
            (
                "https://cdn.jsdelivr.net/gh/notofonts/noto-cjk@main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Bold.otf",
                "overseas",
            ),
            (
                "https://raw.githubusercontent.com/notofonts/noto-cjk/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Bold.otf",
                "overseas",
            ),
        ),
    ),
)


def _clean_source_id(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _safe_filename_stem(raw_key: str) -> str:
    cleaned = _UNSAFE_FILE_CHARS_RE.sub("_", raw_key.strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        return "cover"
    return cleaned[:120]


def _dx_base_id_from_numeric(num: int) -> str:
    if 10000 <= num < 100000:
        return str(num - 10000)
    return str(num)


def _route_for_url(url: str) -> RouteKind:
    host = (urlsplit(url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return "domestic"
    for domain in DEFAULT_DOMESTIC_DOMAINS:
        if host == domain or host.endswith(f".{domain}"):
            return "domestic"
    return "overseas"


def _is_safe_dxrating_image_name(image_name: str) -> bool:
    if not image_name or any(ch.isspace() for ch in image_name):
        return False
    if "/" in image_name or "\\" in image_name or ".." in image_name:
        return False
    return True


def _dxrating_cover_filename(image_name: str) -> str:
    lower = image_name.lower()
    if lower.endswith(KNOWN_IMAGE_EXTENSIONS):
        return image_name
    # Live-verified: 1826/1826 dxdata imageName values are extensionless SHA-256 hashes served as .jpg.
    return f"{image_name}.jpg"


def resolve_cover_ids(
    chart: CanonicalChart,
) -> tuple[str, str | None, str | None, str | None]:
    """Normalize chart source IDs for cover lookup.

    Returns:
        `(cover_key, base_id, df_id, dxrating_image_name)`.
        For DX charts with `10000 <= df_id < 100000`, `base_id` strips the `10000`
        offset (e.g. `11663 -> "1663"`). Falls back to `lxns` song ID when `diving_fish`
        is absent.
    """
    raw_df = _clean_source_id(chart.source_ids.get("diving_fish"))
    raw_lxns = _clean_source_id(chart.source_ids.get("lxns"))
    raw_dx_img = _clean_source_id(chart.source_ids.get("dxrating_image"))
    dxrating_image_name = (
        raw_dx_img if raw_dx_img and _is_safe_dxrating_image_name(raw_dx_img) else None
    )

    df_id: str | None = None
    base_id: str | None = None

    if raw_df is not None:
        if raw_df.isdigit():
            df_num = int(raw_df)
            df_id = str(df_num)
            base_id = _dx_base_id_from_numeric(df_num)
        else:
            df_id = raw_df
            base_id = raw_df

    if base_id is None and raw_lxns is not None:
        if raw_lxns.isdigit():
            base_id = _dx_base_id_from_numeric(int(raw_lxns))
        else:
            base_id = raw_lxns

    cover_key = base_id or df_id or chart.chart_uid
    return cover_key, base_id, df_id, dxrating_image_name


def build_cover_candidates(
    chart: CanonicalChart,
    *,
    custom_base_urls: Sequence[str] | None = None,
) -> list[tuple[str, RouteKind]]:
    """Build ordered `(url, route_kind)` cover download candidates for a chart."""
    _, base_id, df_id, dxrating_image_name = resolve_cover_ids(chart)

    df_id_5 = f"{int(df_id):05d}" if df_id is not None and df_id.isdigit() else ""
    base_id_5 = f"{int(base_id):05d}" if base_id is not None and base_id.isdigit() else ""
    placeholders: dict[str, str] = {
        "base_id": base_id or "",
        "df_id": df_id or "",
        "df_id_5": df_id_5,
        "base_id_5": base_id_5,
        "image_name": dxrating_image_name or "",
    }

    candidates: list[tuple[str, RouteKind]] = []
    seen_urls: set[str] = set()

    def _add(url: str, route: RouteKind) -> None:
        if url and url not in seen_urls:
            seen_urls.add(url)
            candidates.append((url, route))

    # 0) User-configured custom cover mirrors/templates.
    if custom_base_urls:
        for raw_template in custom_base_urls:
            template = raw_template.strip()
            if not template:
                continue
            found_keys = _PLACEHOLDER_RE.findall(template)
            if found_keys:
                if any(k not in placeholders or not placeholders[k] for k in found_keys):
                    continue
                try:
                    url = template.format(**placeholders)
                except (KeyError, ValueError):
                    continue
            else:
                if not base_id:
                    continue
                url = f"{template.rstrip('/')}/{base_id}.png"
            _add(url, _route_for_url(url))

    # 1) LXNS domestic primary (fastest coverage for newly released charts).
    if base_id is not None:
        _add(LXNS_JACKET_URL_TEMPLATE.format(base_id=base_id), "domestic")

    # 2) Diving-Fish full 5-digit ID (domestic).
    if df_id_5:
        _add(DIVING_FISH_COVER_URL_TEMPLATE.format(id_5=df_id_5), "domestic")

    # 3) Diving-Fish base 5-digit ID (DX reusing SD jacket, domestic).
    if base_id_5 and base_id != df_id:
        _add(DIVING_FISH_COVER_URL_TEMPLATE.format(id_5=base_id_5), "domestic")

    # 4) DXRating overseas fallback (`.jpg` verified live against shama.dxrating.net).
    if dxrating_image_name is not None:
        filename = _dxrating_cover_filename(dxrating_image_name)
        _add(DXRATING_COVER_URL_TEMPLATE.format(filename=filename), "overseas")

    return candidates


def _normalize_cover_png(raw_bytes: bytes, *, thumb_size: int = DEFAULT_COVER_THUMB_SIZE) -> bytes:
    """Decode image bytes via Pillow, resize to square PNG thumbnail, and optimize."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        has_alpha = img.mode in ("RGBA", "LA") or (
            img.mode == "P" and "transparency" in img.info
        )
        converted = img.convert("RGBA" if has_alpha else "RGB")
        resized = ImageOps.fit(
            converted,
            (thumb_size, thumb_size),
            method=Image.Resampling.LANCZOS,
        )
        buf = io.BytesIO()
        resized.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.parent / f".{dest.name}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    try:
        tmp_path.write_bytes(data)
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def encode_cover_data_uri(path: Path) -> str:
    """Encode a cached PNG cover file as a self-contained base64 data URI."""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def load_cover_data_uris(paths_by_uid: Mapping[str, Path | None]) -> dict[str, str]:
    """Convert `{chart_uid: local_path | None}` into `{chart_uid: data_uri}`, deduplicating reads."""
    uri_cache: dict[Path, str] = {}
    out: dict[str, str] = {}
    for uid, path in paths_by_uid.items():
        if path is None:
            continue
        try:
            resolved = path.resolve()
            if resolved not in uri_cache:
                if not resolved.is_file():
                    continue
                uri_cache[resolved] = encode_cover_data_uri(resolved)
            out[uid] = uri_cache[resolved]
        except OSError as exc:
            logger.debug("Failed to read cached cover %s for %s: %s", path, uid, exc)
    return out


class CoverCache:
    """Disk + SQLite-negative-cached song jacket fetcher backed by `SmartHttpRouter`."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        store: SQLiteStore | None = None,
        router: SmartHttpRouter | None = None,
        custom_base_urls: Sequence[str] | None = None,
        thumb_size: int = DEFAULT_COVER_THUMB_SIZE,
        negative_ttl_sec: int = DEFAULT_NEGATIVE_TTL_SEC,
        positive_ttl_sec: int = DEFAULT_POSITIVE_TTL_SEC,
        request_timeout: float = 12.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.covers_dir = self.data_dir / "assets" / "covers"
        self.store = store
        self.router = router
        self.custom_base_urls = tuple(custom_base_urls) if custom_base_urls else None
        self.thumb_size = max(32, int(thumb_size))
        self.negative_ttl_sec = max(0, int(negative_ttl_sec))
        self.positive_ttl_sec = max(0, int(positive_ttl_sec))
        self.request_timeout = float(request_timeout)

    def get_cover_path(self, cover_key: str) -> Path:
        """Return the safe local disk path for a normalized `cover_key`."""
        stem = _safe_filename_stem(cover_key)
        dest = (self.covers_dir / f"{stem}.png").resolve()
        if dest.parent != self.covers_dir.resolve():
            raise ValueError(f"Unsafe cover_key path: {cover_key!r}")
        return dest

    async def _fetch_cover_for_chart(
        self,
        chart: CanonicalChart,
        *,
        cover_key: str,
        router: SmartHttpRouter,
    ) -> Path | None:
        dest = self.get_cover_path(cover_key)
        if dest.is_file() and dest.stat().st_size > 0:
            return dest

        if self.store is not None and self.store.is_cover_negative_cached(cover_key):
            return None

        candidates = build_cover_candidates(chart, custom_base_urls=self.custom_base_urls)
        if not candidates:
            return None

        saw_transient_error = False
        attempted = 0
        for url, route in candidates:
            attempted += 1
            try:
                resp = await router.request("GET", url, route=route, retries=0)
            except (httpx.HTTPError, OSError) as exc:
                saw_transient_error = True
                logger.debug("Cover fetch transient error for %s (%s): %s", cover_key, url, exc)
                continue

            if resp.status_code == 200:
                try:
                    png_bytes = await asyncio.to_thread(
                        _normalize_cover_png,
                        resp.content,
                        thumb_size=self.thumb_size,
                    )
                except (UnidentifiedImageError, OSError, ValueError) as exc:
                    saw_transient_error = True
                    logger.debug("Cover decode failed for %s (%s): %s", cover_key, url, exc)
                    continue

                await asyncio.to_thread(_atomic_write_bytes, dest, png_bytes)
                if self.store is not None:
                    self.store.set_cover_cache(
                        cover_key,
                        status="ok",
                        file_path=str(dest),
                        ttl_sec=self.positive_ttl_sec,
                    )
                return dest

            if resp.status_code in (404, 410):
                continue

            # 429, 5xx, 403, etc. are NOT definitive misses -> never negative-cache.
            saw_transient_error = True
            logger.debug("Cover source returned HTTP %d for %s (%s)", resp.status_code, cover_key, url)

        if not saw_transient_error and attempted > 0 and self.store is not None:
            self.store.set_cover_cache(
                cover_key,
                status="not_found",
                file_path=None,
                ttl_sec=self.negative_ttl_sec,
            )
        return None

    async def prefetch_covers(
        self,
        charts: Sequence[CanonicalChart],
        *,
        max_concurrency: int = DEFAULT_COVER_CONCURRENCY,
    ) -> dict[str, Path | None]:
        """Concurrently fetch/cache covers for `charts`, deduplicating by `cover_key`.

        Returns:
            Mapping from `chart.chart_uid` to local thumbnail `Path` (or `None` when unavailable).
        """
        if not charts:
            return {}

        key_to_chart: dict[str, CanonicalChart] = {}
        uid_to_key: dict[str, str] = {}
        for chart in charts:
            cover_key, _, _, _ = resolve_cover_ids(chart)
            uid_to_key[chart.chart_uid] = cover_key
            key_to_chart.setdefault(cover_key, chart)

        sem = asyncio.Semaphore(max(1, int(max_concurrency)))
        key_results: dict[str, Path | None] = {}

        async def _worker(router: SmartHttpRouter, cover_key: str, chart: CanonicalChart) -> None:
            # Fast-path disk hit without contending on network semaphore.
            dest = self.get_cover_path(cover_key)
            if dest.is_file() and dest.stat().st_size > 0:
                key_results[cover_key] = dest
                return
            async with sem:
                key_results[cover_key] = await self._fetch_cover_for_chart(
                    chart,
                    cover_key=cover_key,
                    router=router,
                )

        if self.router is not None:
            await asyncio.gather(
                *(_worker(self.router, ck, ch) for ck, ch in key_to_chart.items())
            )
        else:
            async with SmartHttpRouter(timeout=self.request_timeout, default_retries=0) as temp_router:
                await asyncio.gather(
                    *(_worker(temp_router, ck, ch) for ck, ch in key_to_chart.items())
                )

        return {uid: key_results.get(ck) for uid, ck in uid_to_key.items()}


def _list_font_files_in_dir(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    found: list[str] = []
    for entry in sorted(directory.iterdir()):
        if entry.is_file() and entry.suffix.lower() in SUPPORTED_FONT_EXTENSIONS and entry.stat().st_size > 0:
            found.append(str(entry.resolve()))
    return found


def _dedupe_paths(paths: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths:
        if not raw:
            continue
        resolved = str(Path(raw).expanduser().resolve(strict=False))
        if resolved in seen:
            continue
        seen.add(resolved)
        out.append(resolved)
    return out


def _fc_match_font(pattern: str) -> str | None:
    try:
        proc = subprocess.run(
            ["fc-match", "-f", "%{file}\n", pattern],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    candidate = proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else ""
    if not candidate:
        return None
    path = Path(candidate)
    if path.is_file() and path.suffix.lower() in SUPPORTED_FONT_EXTENSIONS:
        # Guard against fc-match falling back to a Latin-only font like DejaVuSans.
        lower_name = path.name.lower()
        cjk_markers = ("cjk", "noto", "han", "wqy", "zenhei", "microhei", "droid", "pingfang", "msyh", "hiragino", "heiti", "song", "kaiti", "wenkai", "uming", "ukai", "sarasa", "harmony", "misans", "oppo")
        if any(marker in lower_name for marker in cjk_markers):
            return str(path.resolve())
    return None


def _is_valid_font_bytes(data: bytes) -> bool:
    return len(data) >= 4 and data[:4] in FONT_MAGIC_PREFIXES


class FontManager:
    """Resolves CJK + Japanese + Latin font files for `resvg-py` with optional auto-download."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        radar_font_path: str | None = None,
        card_font_dir: Path | str | None = None,
        auto_download_fonts: bool = True,
        router: SmartHttpRouter | None = None,
        font_sources: Sequence[FontDownloadSpec] | None = None,
        request_timeout: float = 60.0,
        download_retry_cooldown_sec: float = 60.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.fonts_dir = self.data_dir / "assets" / "fonts"
        self.radar_font_path = radar_font_path
        self.card_font_dir = Path(card_font_dir).expanduser() if card_font_dir else None
        self.auto_download_fonts = bool(auto_download_fonts)
        self.router = router
        self.font_sources: tuple[FontDownloadSpec, ...] = (
            tuple(font_sources) if font_sources is not None else DEFAULT_FONT_SOURCES
        )
        self.request_timeout = float(request_timeout)
        self.download_retry_cooldown_sec = max(0.0, float(download_retry_cooldown_sec))

        self._resolved_fonts: list[str] | None = None
        self._last_failed_download_at: float | None = None
        self._lock = asyncio.Lock()

    def _discover_local_fonts(self) -> list[str]:
        # 1) Explicit radar_font_path + card_font_dir.
        explicit: list[str] = []
        if self.radar_font_path:
            explicit_path = Path(self.radar_font_path).expanduser()
            if explicit_path.is_file() and explicit_path.stat().st_size > 0:
                explicit.append(str(explicit_path.resolve()))
        if self.card_font_dir is not None:
            explicit.extend(_list_font_files_in_dir(self.card_font_dir))
        if explicit:
            return _dedupe_paths(explicit)

        # 2) Cached downloaded fonts under {data_dir}/assets/fonts/.
        cached = _list_font_files_in_dir(self.fonts_dir)
        if cached:
            return _dedupe_paths(cached)

        # 3) System CJK font paths + fc-match (:lang=zh and :lang=ja).
        system_fonts: list[str] = []
        for raw_path in SYSTEM_CJK_FONT_CANDIDATES:
            candidate = Path(raw_path)
            if candidate.is_file() and candidate.stat().st_size > 0:
                system_fonts.append(str(candidate.resolve()))
        for pattern in (":lang=zh", ":lang=ja"):
            matched = _fc_match_font(pattern)
            if matched:
                system_fonts.append(matched)
        return _dedupe_paths(system_fonts)

    def get_cached_font_files(self) -> list[str]:
        """Synchronously return resolved/local CJK font files without any network I/O."""
        if self._resolved_fonts is not None:
            return list(self._resolved_fonts)
        local = self._discover_local_fonts()
        if local:
            self._resolved_fonts = list(local)
        return list(local)

    async def _download_fonts(self) -> list[str]:
        downloaded: list[str] = []

        async def _run_with_router(router: SmartHttpRouter) -> None:
            for spec in self.font_sources:
                dest = self.fonts_dir / spec.filename
                if dest.is_file() and dest.stat().st_size > 0:
                    downloaded.append(str(dest.resolve()))
                    continue
                for url, route in spec.urls:
                    try:
                        resp = await router.request("GET", url, route=route, retries=None)
                    except (httpx.HTTPError, OSError) as exc:
                        logger.warning("Font download failed for %s from %s: %s", spec.filename, url, exc)
                        continue
                    if resp.status_code != 200:
                        logger.warning(
                            "Font mirror returned HTTP %d for %s: %s",
                            resp.status_code,
                            spec.filename,
                            url,
                        )
                        continue
                    if not _is_valid_font_bytes(resp.content):
                        logger.warning(
                            "Downloaded font payload failed magic-byte check for %s from %s",
                            spec.filename,
                            url,
                        )
                        continue
                    await asyncio.to_thread(_atomic_write_bytes, dest, resp.content)
                    downloaded.append(str(dest.resolve()))
                    logger.info("Downloaded CJK font %s (%d bytes) to %s", spec.filename, len(resp.content), dest)
                    break

        if self.router is not None:
            await _run_with_router(self.router)
        else:
            async with SmartHttpRouter(timeout=self.request_timeout, default_retries=1) as temp_router:
                await _run_with_router(temp_router)

        return _dedupe_paths(downloaded)

    async def ensure_fonts(self, *, force_rediscover: bool = False) -> list[str]:
        """Return usable CJK font paths, auto-downloading open-source fonts when needed."""
        if not force_rediscover and self._resolved_fonts is not None:
            return list(self._resolved_fonts)

        async with self._lock:
            if not force_rediscover and self._resolved_fonts is not None:
                return list(self._resolved_fonts)

            local = self._discover_local_fonts()
            if local:
                self._resolved_fonts = list(local)
                return list(local)

            if not self.auto_download_fonts:
                return []

            now = time.monotonic()
            if (
                not force_rediscover
                and self._last_failed_download_at is not None
                and (now - self._last_failed_download_at) < self.download_retry_cooldown_sec
            ):
                return []

            downloaded = await self._download_fonts()
            if downloaded:
                self._resolved_fonts = list(downloaded)
                self._last_failed_download_at = None
                return list(downloaded)

            self._last_failed_download_at = now
            return []


__all__ = [
    "CoverCache",
    "DEFAULT_COVER_CONCURRENCY",
    "DEFAULT_COVER_THUMB_SIZE",
    "DEFAULT_FONT_SOURCES",
    "DEFAULT_NEGATIVE_TTL_SEC",
    "DEFAULT_POSITIVE_TTL_SEC",
    "DIVING_FISH_COVER_URL_TEMPLATE",
    "DXRATING_COVER_URL_TEMPLATE",
    "FontDownloadSpec",
    "FontManager",
    "LXNS_JACKET_URL_TEMPLATE",
    "SYSTEM_CJK_FONT_CANDIDATES",
    "build_cover_candidates",
    "encode_cover_data_uri",
    "load_cover_data_uris",
    "resolve_cover_ids",
]
