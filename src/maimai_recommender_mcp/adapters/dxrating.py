"""DXRating community tags and aliases adapter (`miruku.dxrating.net/api/v1/dxdata`).

Live-verified schema notes:
- `songs[]` have `id: "dsng_*"`, `title`, and `sheets[]`.
- `sheets[]` have `id: "dsht_*"`, `type` in `("dx", "std", "utage", "utage2p")`,
  `difficulty` in `("basic", "advanced", "expert", "master", "remaster", ...)`,
  and optional `internalId: int` matching `int(diving_fish_song["id"])` with
  100% accuracy (1370/1370 non-utage, 0 collisions).
- `tags[]` have 21 community tags with `localized_name["zh-Hans"]`.
- `tagSongs[]` joins `sheet_id` (`dsht_*`) -> `tag_id`.
- `aliases[]` joins `song_id` (`dsng_*`) -> `name`.
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any

import httpx

from maimai_recommender_mcp.adapters.base import ChartTagsPayload, TagAdapter
from maimai_recommender_mcp.schema import ChartType

if TYPE_CHECKING:
    from maimai_recommender_mcp.net.router import SmartHttpRouter

DEFAULT_DXDATA_URL = "https://miruku.dxrating.net/api/v1/dxdata"

DXRATING_DIFFICULTY_MAP: dict[str, int] = {
    "basic": 0,
    "advanced": 1,
    "expert": 2,
    "master": 3,
    "remaster": 4,
}

DXRATING_TYPE_MAP: dict[str, ChartType] = {
    "std": "sd",
    "sd": "sd",
    "dx": "dx",
}

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """Normalize a song title for fallback cross-source matching."""
    normalized = unicodedata.normalize("NFKC", title).casefold()
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


class DXRatingError(RuntimeError):
    """Raised when DXRating API returns an invalid or error payload."""


class DXRatingAdapter(TagAdapter):
    """Adapter for DXRating `dxdata` community chart style tags and aliases."""

    name = "dxrating"

    def __init__(
        self,
        *,
        url: str = DEFAULT_DXDATA_URL,
        timeout: float = 45.0,
        locale: str = "zh-Hans",
        client: httpx.AsyncClient | None = None,
        router: SmartHttpRouter | None = None,
    ) -> None:
        self.url = url
        self.timeout = timeout
        self.locale = locale
        self._client = client
        self._router = router

    async def _get(self, *, headers: dict[str, str] | None = None) -> httpx.Response:
        if self._router is not None:
            return await self._router.request(
                "GET",
                self.url,
                route="overseas",
                headers=headers,
            )
        if self._client is not None:
            return await self._client.get(self.url, headers=headers)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.get(self.url, headers=headers)

    def _resolve_tag_name(self, tag: dict[str, Any]) -> str | None:
        localized = tag.get("localized_name") or {}
        if isinstance(localized, dict):
            for key in (self.locale, "zh-Hans", "zh", "ja", "en"):
                val = localized.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        fallback = tag.get("name")
        if isinstance(fallback, str) and fallback.strip():
            return fallback.strip()
        return None

    def parse_dxdata(self, data: dict[str, Any]) -> list[ChartTagsPayload]:
        """Parse DXRating `dxdata` JSON into normalized `ChartTagsPayload` rows."""
        songs = data.get("songs")
        if not isinstance(songs, list):
            raise DXRatingError("Missing 'songs' list in DXRating dxdata payload")

        tag_names: dict[Any, str] = {}
        for tag in data.get("tags") or []:
            if not isinstance(tag, dict) or "id" not in tag:
                continue
            resolved = self._resolve_tag_name(tag)
            if resolved:
                tag_names[tag["id"]] = resolved

        tags_by_sheet_id: dict[str, list[str]] = {}
        tags_by_song_key: dict[tuple[str, str, str], list[str]] = {}
        for entry in data.get("tagSongs") or []:
            if not isinstance(entry, dict):
                continue
            tag_name = tag_names.get(entry.get("tag_id"))
            if not tag_name:
                continue
            sheet_id = entry.get("sheet_id")
            if isinstance(sheet_id, str) and sheet_id:
                tags_by_sheet_id.setdefault(sheet_id, []).append(tag_name)
            song_id = entry.get("song_id")
            sheet_type = entry.get("sheet_type")
            sheet_diff = entry.get("sheet_difficulty")
            if song_id and sheet_type and sheet_diff:
                key = (str(song_id), str(sheet_type).lower(), str(sheet_diff).lower())
                tags_by_song_key.setdefault(key, []).append(tag_name)

        aliases_by_song_id: dict[str, list[str]] = {}
        for alias_entry in data.get("aliases") or []:
            if not isinstance(alias_entry, dict):
                continue
            song_id = alias_entry.get("song_id")
            alias_name = alias_entry.get("name")
            if isinstance(song_id, str) and isinstance(alias_name, str) and alias_name.strip():
                aliases_by_song_id.setdefault(song_id, []).append(alias_name.strip())

        payloads: list[ChartTagsPayload] = []
        for song in songs:
            if not isinstance(song, dict):
                continue
            dx_song_id = str(song.get("id") or "")
            title = str(song.get("title") or "")
            raw_image = song.get("imageName")
            image_name = (
                raw_image.strip()
                if isinstance(raw_image, str) and raw_image.strip()
                else None
            )
            song_aliases = _dedupe_preserve_order(aliases_by_song_id.get(dx_song_id, []))

            for sheet in song.get("sheets") or []:
                if not isinstance(sheet, dict):
                    continue
                raw_type = str(sheet.get("type") or "").strip().lower()
                chart_type = DXRATING_TYPE_MAP.get(raw_type)
                if chart_type is None:
                    # Skip utage / utage2p sheets.
                    continue

                raw_diff = str(sheet.get("difficulty") or "").strip().lower()
                level_index = DXRATING_DIFFICULTY_MAP.get(raw_diff)
                if level_index is None:
                    continue

                sheet_id = str(sheet.get("id") or "")
                raw_tags = tags_by_sheet_id.get(sheet_id)
                if raw_tags is None:
                    raw_tags = tags_by_song_key.get((dx_song_id, raw_type, raw_diff), [])
                sheet_tags = _dedupe_preserve_order(raw_tags)

                if not sheet_tags and not song_aliases and not image_name:
                    continue

                internal_id = sheet.get("internalId")
                source_song_id: str | None = None
                if internal_id is not None:
                    try:
                        source_song_id = str(int(internal_id))
                    except (TypeError, ValueError):
                        source_song_id = None

                payloads.append(
                    ChartTagsPayload(
                        source=self.name,
                        title=title,
                        chart_type=chart_type,
                        level_index=level_index,
                        source_song_id=source_song_id,
                        tags=sheet_tags,
                        aliases=song_aliases,
                        image_name=image_name,
                    )
                )

        return payloads

    async def fetch_tags(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[ChartTagsPayload], str | None] | None:
        """Fetch DXRating `dxdata` with ETag (`If-None-Match` -> 304) support."""
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag

        resp = await self._get(headers=headers)
        if resp.status_code == 304:
            return None
        resp.raise_for_status()

        data = resp.json()
        if not isinstance(data, dict):
            raise DXRatingError(f"Expected dict from DXRating dxdata, got {type(data).__name__}")
        return self.parse_dxdata(data), resp.headers.get("ETag")


__all__ = [
    "DEFAULT_DXDATA_URL",
    "DXRATING_DIFFICULTY_MAP",
    "DXRATING_TYPE_MAP",
    "DXRatingAdapter",
    "DXRatingError",
    "normalize_title",
]
