"""LXNS (落雪咖啡屋) adapter implementing optional catalog and score contracts.

Supports:
- `GET /api/v0/maimai/song/list?notes=true` (optional catalog metadata)
- `GET /api/v0/maimai/player/{friend_code}/bests` (B35 + B15; also used for `fetch_peer_bests`)
- `GET /api/v0/maimai/player/{friend_code}/scores` (full historical scores when token allows)
- Auth header: `Authorization` (developer token, default) or `X-User-Token` (personal token).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal

import httpx

from maimai_recommender_mcp.adapters.base import CatalogAdapter, ScoreAdapter
from maimai_recommender_mcp.adapters.dxrating import normalize_title
from maimai_recommender_mcp.data.rating import calc_chart_rating
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartNotes,
    ChartType,
    PlayerSnapshot,
    make_chart_uid,
)

if TYPE_CHECKING:
    from maimai_recommender_mcp.net.router import SmartHttpRouter

DEFAULT_LXNS_BASE_URL = "https://maimai.lxns.net/api/v0/maimai"
UTAGE_GENRE = "宴会場"
UTAGE_MIN_ID = 100000


class LxnsError(RuntimeError):
    """Raised when the LXNS API returns an error or invalid response."""


def _normalize_lxns_type(raw_type: str) -> ChartType | None:
    lowered = raw_type.strip().lower()
    if lowered == "dx":
        return "dx"
    if lowered in ("standard", "sd", "std"):
        return "sd"
    return None


def _resolve_chart(
    song_id: str,
    chart_type: ChartType,
    level_index: int,
    song_name: str | None,
    charts_by_source_id: dict[str, list[CanonicalChart]] | None,
) -> CanonicalChart | None:
    if not charts_by_source_id:
        return None

    candidate_ids: list[str] = [song_id]
    try:
        numeric_id = int(song_id)
    except (TypeError, ValueError):
        numeric_id = None

    if numeric_id is not None:
        # LXNS uses base song_id for both standard and dx, whereas Diving-Fish offsets DX by +10000.
        if chart_type == "dx" and numeric_id < 10000:
            candidate_ids.append(str(numeric_id + 10000))
        elif chart_type == "sd" and 10000 <= numeric_id < UTAGE_MIN_ID:
            candidate_ids.append(str(numeric_id - 10000))

    for cid in candidate_ids:
        for chart in charts_by_source_id.get(cid) or []:
            if chart.chart_type == chart_type and chart.level_index == level_index:
                return chart

    if song_name:
        norm_name = normalize_title(song_name)
        seen: set[str] = set()
        for charts in charts_by_source_id.values():
            for chart in charts:
                if chart.chart_uid in seen:
                    continue
                seen.add(chart.chart_uid)
                if (
                    chart.chart_type == chart_type
                    and chart.level_index == level_index
                    and normalize_title(chart.title) == norm_name
                ):
                    return chart

    return None


def _unwrap_data(payload: Any) -> Any:
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _parse_lxns_notes(raw_notes: Any) -> ChartNotes:
    if isinstance(raw_notes, dict):
        return ChartNotes(
            tap=int(raw_notes.get("tap") or 0),
            hold=int(raw_notes.get("hold") or 0),
            slide=int(raw_notes.get("slide") or 0),
            touch=int(raw_notes.get("touch") or 0),
            break_=int(raw_notes.get("break") or 0),
        )
    if isinstance(raw_notes, list):
        return ChartNotes.from_raw_list(raw_notes)
    return ChartNotes()


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _build_snapshot(
    *,
    account_key: str,
    display_name: str | None,
    scores: list[CanonicalScore],
    is_full_records: bool,
) -> PlayerSnapshot:
    b35_sorted = sorted(
        (s for s in scores if s.in_b50 and not s.is_b15),
        key=lambda s: (s.official_rating, s.achievement),
        reverse=True,
    )[:35]
    b15_sorted = sorted(
        (s for s in scores if s.in_b50 and s.is_b15),
        key=lambda s: (s.official_rating, s.achievement),
        reverse=True,
    )[:15]
    b35_rating = sum(s.official_rating for s in b35_sorted)
    b15_rating = sum(s.official_rating for s in b15_sorted)
    return PlayerSnapshot(
        account_key=account_key,
        source="lxns",
        display_name=display_name,
        total_rating=b35_rating + b15_rating,
        b35_rating=b35_rating,
        b15_rating=b15_rating,
        b35_floor=b35_sorted[-1].official_rating if b35_sorted else 0,
        b15_floor=b15_sorted[-1].official_rating if b15_sorted else 0,
        scores=scores,
        b35_uids=[s.chart_uid for s in b35_sorted],
        b15_uids=[s.chart_uid for s in b15_sorted],
        is_full_records=is_full_records,
        synced_at=datetime.now(timezone.utc),
    )


class LxnsAdapter(CatalogAdapter, ScoreAdapter):
    """Adapter for the LXNS (落雪) maimai DX API v0."""

    name = "lxns"

    def __init__(
        self,
        friend_code: str | None = None,
        api_token: str | None = None,
        *,
        token_header: Literal["Authorization", "X-User-Token"] = "Authorization",
        base_url: str = DEFAULT_LXNS_BASE_URL,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
        router: SmartHttpRouter | None = None,
    ) -> None:
        self.friend_code = friend_code
        self.api_token = api_token
        self.token_header = token_header
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client
        self._router = router

    def _auth_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.api_token:
            headers[self.token_header] = self.api_token
        if extra:
            headers.update(extra)
        return headers

    async def _get(self, path: str, *, extra_headers: dict[str, str] | None = None) -> httpx.Response:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = self._auth_headers(extra_headers)
        if self._router is not None:
            return await self._router.request(
                "GET",
                url,
                route="domestic",
                headers=headers,
            )
        if self._client is not None:
            return await self._client.get(url, headers=headers)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.get(url, headers=headers)

    async def fetch_catalog(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[CanonicalChart], str | None] | None:
        """Optionally fetch LXNS `/song/list?notes=true` into `CanonicalChart` objects."""
        extra: dict[str, str] = {}
        if etag:
            extra["If-None-Match"] = etag

        resp = await self._get("/song/list?notes=true", extra_headers=extra)
        if resp.status_code == 304:
            return None
        resp.raise_for_status()

        data = _unwrap_data(resp.json())
        songs = data.get("songs", []) if isinstance(data, dict) else []
        charts: list[CanonicalChart] = []

        for song in songs:
            if not isinstance(song, dict):
                continue
            song_id = str(song["id"])
            genre = _optional_str(song.get("genre"))
            try:
                numeric_id = int(song_id)
            except (TypeError, ValueError):
                numeric_id = 0
            if genre == UTAGE_GENRE or numeric_id >= UTAGE_MIN_ID:
                continue

            title = str(song.get("title") or "")
            artist = _optional_str(song.get("artist"))
            bpm_raw = song.get("bpm")
            bpm = float(bpm_raw) if bpm_raw not in (None, 0, "") else None
            difficulties = song.get("difficulties") or {}

            for raw_type, diff_list in difficulties.items():
                chart_type = _normalize_lxns_type(str(raw_type))
                if chart_type is None or not isinstance(diff_list, list):
                    continue
                for idx, diff in enumerate(diff_list):
                    if not isinstance(diff, dict):
                        continue
                    level_index = int(diff.get("level_index", idx))
                    if not (0 <= level_index <= 4):
                        continue
                    ds = float(diff.get("level_value") or 0.0)
                    notes = _parse_lxns_notes(diff.get("notes"))
                    charts.append(
                        CanonicalChart(
                            chart_uid=make_chart_uid(f"lxns_{song_id}", chart_type, level_index),
                            title=title,
                            chart_type=chart_type,
                            level_index=level_index,
                            ds=ds,
                            bpm=bpm,
                            notes=notes,
                            source_ids={"lxns": song_id},
                            artist=artist,
                            genre=genre,
                            charter=_optional_str(diff.get("note_designer")),
                            level_label=_optional_str(diff.get("level")),
                            version=_optional_str(diff.get("version")),
                        )
                    )

        return charts, resp.headers.get("ETag")

    def _record_to_score(
        self,
        record: dict[str, Any],
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None,
        is_b15_override: bool | None,
        in_b50: bool,
        synced_at: datetime,
    ) -> CanonicalScore | None:
        raw_song_id = record.get("id") if record.get("id") is not None else record.get("song_id")
        if raw_song_id is None:
            return None
        try:
            if int(raw_song_id) >= UTAGE_MIN_ID:
                return None
        except (TypeError, ValueError):
            pass

        chart_type = _normalize_lxns_type(str(record.get("type") or ""))
        if chart_type is None:
            return None
        level_index = int(record.get("level_index", 0))
        if not (0 <= level_index <= 4):
            return None

        song_id = str(raw_song_id)
        song_name = _optional_str(record.get("song_name") or record.get("title"))
        matched = _resolve_chart(song_id, chart_type, level_index, song_name, charts_by_source_id)
        chart_uid = (
            matched.chart_uid
            if matched is not None
            else make_chart_uid(song_id, chart_type, level_index)
        )

        # Strictly compute official_rating using official `ds`.
        raw_ds = record.get("level_value")
        if raw_ds is None:
            raw_ds = record.get("ds")
        ds = matched.ds if matched is not None else float(raw_ds or 0.0)
        achievement = float(record.get("achievements") or record.get("achievement") or 0.0)
        official_rating = calc_chart_rating(ds, achievement) if ds > 0 else 0

        is_b15 = (
            is_b15_override
            if is_b15_override is not None
            else (matched.is_new if matched is not None else False)
        )

        return CanonicalScore(
            chart_uid=chart_uid,
            achievement=achievement,
            dx_score=int(record.get("dx_score") or record.get("dxScore") or 0),
            fc=_optional_str(record.get("fc")),
            fs=_optional_str(record.get("fs")),
            official_rating=official_rating,
            source=self.name,
            synced_at=synced_at,
            is_b15=is_b15,
            in_b50=in_b50,
        )

    async def _fetch_bests_raw(self, friend_code: str) -> dict[str, Any]:
        resp = await self._get(f"/player/{friend_code}/bests")
        if resp.status_code in (400, 401, 403, 404):
            raise LxnsError(
                f"Failed to fetch LXNS bests for {friend_code!r} (HTTP {resp.status_code}): "
                "check friend code, token, or privacy settings"
            )
        resp.raise_for_status()
        data = _unwrap_data(resp.json())
        if not isinstance(data, dict):
            raise LxnsError(f"Expected dict from LXNS /bests, got {type(data).__name__}")
        return data

    async def fetch_peer_bests(
        self,
        account: str,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch a peer's B50 snapshot from LXNS `/player/{friend_code}/bests`."""
        return await self.fetch_player_snapshot(
            account,
            charts_by_source_id=charts_by_source_id,
            fetch_full_scores=False,
        )

    async def fetch_player_snapshot(
        self,
        account: str | None = None,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        fetch_full_scores: bool = True,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch LXNS B50 and optionally merge full `/scores` records."""
        friend_code = (account or self.friend_code or "").strip()
        if not friend_code:
            raise ValueError("LXNS friend_code must be provided.")

        bests_data = await self._fetch_bests_raw(friend_code)
        now = datetime.now(timezone.utc)

        by_uid: dict[str, CanonicalScore] = {}
        b15_uids: set[str] = set()
        b50_uids: set[str] = set()

        for rec in bests_data.get("standard") or []:
            score = self._record_to_score(
                rec,
                charts_by_source_id=charts_by_source_id,
                is_b15_override=False,
                in_b50=True,
                synced_at=now,
            )
            if score is not None:
                by_uid[score.chart_uid] = score
                b50_uids.add(score.chart_uid)

        for rec in bests_data.get("dx") or []:
            score = self._record_to_score(
                rec,
                charts_by_source_id=charts_by_source_id,
                is_b15_override=True,
                in_b50=True,
                synced_at=now,
            )
            if score is not None:
                by_uid[score.chart_uid] = score
                b50_uids.add(score.chart_uid)
                b15_uids.add(score.chart_uid)

        is_full_records = False
        if fetch_full_scores and self.api_token:
            scores_resp = await self._get(f"/player/{friend_code}/scores")
            if scores_resp.status_code == 200:
                raw_scores = _unwrap_data(scores_resp.json())
                if isinstance(raw_scores, list):
                    is_full_records = True
                    for rec in raw_scores:
                        score = self._record_to_score(
                            rec,
                            charts_by_source_id=charts_by_source_id,
                            is_b15_override=None,
                            in_b50=False,
                            synced_at=now,
                        )
                        if score is None:
                            continue
                        is_b15 = True if score.chart_uid in b15_uids else score.is_b15
                        in_b50 = score.chart_uid in b50_uids
                        score = score.model_copy(update={"is_b15": is_b15, "in_b50": in_b50})
                        existing = by_uid.get(score.chart_uid)
                        if existing is None or (score.achievement, score.dx_score) > (
                            existing.achievement,
                            existing.dx_score,
                        ):
                            by_uid[score.chart_uid] = score
            elif scores_resp.status_code not in (403, 404):
                scores_resp.raise_for_status()

        return _build_snapshot(
            account_key=f"{self.name}:{friend_code}",
            display_name=friend_code,
            scores=list(by_uid.values()),
            is_full_records=is_full_records,
        )


__all__ = [
    "DEFAULT_LXNS_BASE_URL",
    "LxnsAdapter",
    "LxnsError",
]
