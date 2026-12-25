"""Diving-Fish (水鱼查分器) adapter implementing catalog, stats, and score contracts.

Live-verified schema notes:
- `/music_data`: `list[dict]`, `id` is always `str`, `type` in `("DX", "SD")`.
  - SD `notes`: 4 elements `[tap, hold, slide, break]` (touch = 0).
  - DX `notes`: 5 elements `[tap, hold, slide, touch, break]`.
  - Utage songs have `genre == '宴会場'` or `int(id) >= 100000` and are excluded
    by default so they never pollute normal B50/tier recommendations.
  - 63+ duplicate titles exist, so charts are ALWAYS keyed by `id`.
- `/chart_stats`: `{"charts": {song_id: list[dict] (len 5, {} for missing)}, "diff_data": ...}`.
  - `dist` has 14 buckets: `D..SS+ (0..11), SSS (12), SSS+ (13)`.
- `/query/player`: `POST {"username": ..., "b50": True}` returns public B50 (`sd` = B35, `dx` = B15).
- `/player/records`: `GET` with `Import-Token` header returns full historical records.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import httpx

from maimai_recommender_mcp.adapters.base import (
    CatalogAdapter,
    ChartStatsPayload,
    ScoreAdapter,
    StatsAdapter,
)
from maimai_recommender_mcp.data.rating import B15_SIZE, B35_SIZE, calc_chart_rating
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

DEFAULT_BASE_URL = "https://www.diving-fish.com/api/maimaidxprober"
UTAGE_GENRE = "宴会場"
UTAGE_MIN_ID = 100000


class DivingFishError(RuntimeError):
    """Raised when Diving-Fish API returns an error or invalid payload."""


def is_utage_song(song: dict[str, Any]) -> bool:
    """Return True if a Diving-Fish song entry represents an Utage (宴会場) chart."""
    basic_info = song.get("basic_info") or {}
    if basic_info.get("genre") == UTAGE_GENRE:
        return True
    raw_id = song.get("id")
    if raw_id is not None:
        try:
            if int(raw_id) >= UTAGE_MIN_ID:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _is_utage_id(song_id: str | int | None) -> bool:
    if song_id is None:
        return False
    try:
        return int(song_id) >= UTAGE_MIN_ID
    except (TypeError, ValueError):
        return False


def normalize_chart_type(raw_type: str) -> ChartType:
    """Normalize Diving-Fish chart type strings (`'SD'`/`'DX'`) to canonical `'sd'`/`'dx'`."""
    lowered = raw_type.strip().lower()
    if lowered == "dx":
        return "dx"
    if lowered in ("sd", "std", "standard"):
        return "sd"
    raise ValueError(f"Unsupported Diving-Fish chart type: {raw_type!r}")


def _resolve_chart(
    song_id: str,
    chart_type: ChartType,
    level_index: int,
    charts_by_source_id: dict[str, list[CanonicalChart]] | None,
) -> CanonicalChart | None:
    if not charts_by_source_id:
        return None
    candidates = charts_by_source_id.get(song_id) or []
    for chart in candidates:
        if chart.chart_type == chart_type and chart.level_index == level_index:
            return chart
    for chart in candidates:
        if chart.level_index == level_index:
            return chart
    return None


def _build_snapshot_from_records(
    *,
    account_key: str,
    display_name: str | None,
    scores: list[CanonicalScore],
    is_full_records: bool,
    force_b50_flags: bool = False,
) -> PlayerSnapshot:
    if force_b50_flags:
        b35_sorted = sorted(
            (s for s in scores if not s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B35_SIZE]
        b15_sorted = sorted(
            (s for s in scores if s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B15_SIZE]
        b35_uids = [s.chart_uid for s in b35_sorted]
        b15_uids = [s.chart_uid for s in b15_sorted]
        b50_set = set(b35_uids) | set(b15_uids)
        scores = [
            s.model_copy(update={"in_b50": s.chart_uid in b50_set})
            for s in scores
        ]
    else:
        b35_sorted = sorted(
            (s for s in scores if s.in_b50 and not s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B35_SIZE]
        b15_sorted = sorted(
            (s for s in scores if s.in_b50 and s.is_b15),
            key=lambda s: (s.official_rating, s.achievement),
            reverse=True,
        )[:B15_SIZE]
        b35_uids = [s.chart_uid for s in b35_sorted]
        b15_uids = [s.chart_uid for s in b15_sorted]

    b35_rating = sum(s.official_rating for s in b35_sorted)
    b15_rating = sum(s.official_rating for s in b15_sorted)
    b35_floor = b35_sorted[-1].official_rating if b35_sorted else 0
    b15_floor = b15_sorted[-1].official_rating if b15_sorted else 0

    return PlayerSnapshot(
        account_key=account_key,
        source="diving_fish",
        display_name=display_name,
        total_rating=b35_rating + b15_rating,
        b35_rating=b35_rating,
        b15_rating=b15_rating,
        b35_floor=b35_floor,
        b15_floor=b15_floor,
        scores=scores,
        b35_uids=b35_uids,
        b15_uids=b15_uids,
        is_full_records=is_full_records,
        synced_at=datetime.now(timezone.utc),
    )


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class DivingFishAdapter(CatalogAdapter, StatsAdapter, ScoreAdapter):
    """Adapter for the Diving-Fish (`maimaidx-prober`) public and token-auth APIs."""

    name = "diving_fish"

    def __init__(
        self,
        username: str | None = None,
        import_token: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
        router: SmartHttpRouter | None = None,
    ) -> None:
        self.username = username
        self.import_token = import_token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client
        self._router = router
        self.last_skipped_utage_count: int = 0

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}/{path.lstrip('/')}"
        if self._router is not None:
            return await self._router.request(
                method,
                url,
                route="domestic",
                headers=headers,
                json=json_body,
            )
        if self._client is not None:
            return await self._client.request(method, url, headers=headers, json=json_body)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.request(method, url, headers=headers, json=json_body)

    def parse_catalog(
        self,
        songs: Sequence[dict[str, Any]],
        *,
        include_utage: bool = False,
    ) -> tuple[list[CanonicalChart], int]:
        """Convert Diving-Fish `/music_data` JSON list into `CanonicalChart` objects."""
        charts: list[CanonicalChart] = []
        skipped_utage = 0

        for song in songs:
            song_is_utage = is_utage_song(song)
            if not include_utage and song_is_utage:
                skipped_utage += 1
                continue

            song_id = str(song["id"])
            chart_type = normalize_chart_type(str(song["type"]))
            basic_info = song.get("basic_info") or {}
            title = str(song.get("title") or basic_info.get("title") or "")

            raw_bpm = _optional_float(basic_info.get("bpm"))
            bpm = raw_bpm if raw_bpm is not None and raw_bpm > 0 else None
            is_new = bool(basic_info.get("is_new", False))
            artist = _optional_str(basic_info.get("artist"))
            genre = _optional_str(basic_info.get("genre"))
            version = _optional_str(basic_info.get("from"))

            ds_list = song.get("ds") or []
            level_list = song.get("level") or []
            raw_charts = song.get("charts") or []
            cids = song.get("cids") or []

            for level_index, raw_ds in enumerate(ds_list):
                if level_index > 4:
                    continue
                chart_entry = raw_charts[level_index] if level_index < len(raw_charts) else {}
                raw_notes = chart_entry.get("notes") or []
                notes = ChartNotes.from_raw_list(raw_notes)
                charter = _optional_str(chart_entry.get("charter"))
                level_label = (
                    _optional_str(level_list[level_index])
                    if level_index < len(level_list)
                    else None
                )

                source_ids = {"diving_fish": song_id}
                if level_index < len(cids) and cids[level_index] is not None:
                    source_ids["diving_fish_cid"] = str(cids[level_index])

                charts.append(
                    CanonicalChart(
                        chart_uid=make_chart_uid(song_id, chart_type, level_index),
                        title=title,
                        chart_type=chart_type,
                        level_index=level_index,
                        ds=float(raw_ds),
                        is_new=is_new,
                        bpm=bpm,
                        notes=notes,
                        source_ids=source_ids,
                        artist=artist,
                        genre=genre,
                        version=version,
                        charter=charter,
                        level_label=level_label,
                        is_utage=song_is_utage,
                    )
                )

        self.last_skipped_utage_count = skipped_utage
        return charts, skipped_utage

    async def fetch_catalog(
        self,
        *,
        etag: str | None = None,
        include_utage: bool = False,
    ) -> tuple[list[CanonicalChart], str | None] | None:
        """Fetch Diving-Fish `/music_data` with ETag (`If-None-Match` -> 304) support."""
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag

        resp = await self._request("GET", "/music_data", headers=headers)
        if resp.status_code == 304:
            return None
        resp.raise_for_status()

        payload = resp.json()
        if not isinstance(payload, list):
            raise DivingFishError(f"Expected list from /music_data, got {type(payload).__name__}")
        charts, _ = self.parse_catalog(payload, include_utage=include_utage)
        return charts, resp.headers.get("ETag")

    def parse_stats(self, payload: dict[str, Any]) -> list[ChartStatsPayload]:
        """Convert Diving-Fish `/chart_stats` payload into `ChartStatsPayload` list.

        Uses verified `dist` indices: `12` = SSS, `13` = SSS+.
        Skips empty `{}` difficulty slots cleanly.
        """
        charts_map = payload.get("charts")
        if not isinstance(charts_map, dict):
            raise DivingFishError("Missing 'charts' mapping in /chart_stats payload")

        results: list[ChartStatsPayload] = []
        for song_id, entries in charts_map.items():
            if not isinstance(entries, list):
                continue
            song_id_str = str(song_id)
            for level_index, entry in enumerate(entries):
                if level_index > 4 or not isinstance(entry, dict) or not entry:
                    continue
                cnt_float = float(entry.get("cnt") or 0.0)
                cnt = int(round(cnt_float))
                raw_dist = entry.get("dist")
                dist_list: list[float] | None = None
                sss_rate: float | None = None
                sssp_rate: float | None = None

                if isinstance(raw_dist, list) and len(raw_dist) >= 14:
                    dist_list = [float(x) for x in raw_dist]
                    if cnt_float > 0:
                        sss_rate = min(1.0, max(0.0, (dist_list[12] + dist_list[13]) / cnt_float))
                        sssp_rate = min(1.0, max(0.0, dist_list[13] / cnt_float))

                results.append(
                    ChartStatsPayload(
                        source=self.name,
                        source_song_id=song_id_str,
                        chart_type=None,
                        level_index=level_index,
                        fit_diff=_optional_float(entry.get("fit_diff")),
                        global_avg=_optional_float(entry.get("avg")),
                        std_dev=_optional_float(entry.get("std_dev")),
                        cnt=cnt,
                        sss_rate=sss_rate,
                        sssp_rate=sssp_rate,
                        dist=dist_list,
                    )
                )
        return results

    async def fetch_stats(
        self,
        *,
        etag: str | None = None,
    ) -> tuple[list[ChartStatsPayload], str | None] | None:
        """Fetch Diving-Fish `/chart_stats` with ETag (`If-None-Match` -> 304) support."""
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag

        resp = await self._request("GET", "/chart_stats", headers=headers)
        if resp.status_code == 304:
            return None
        resp.raise_for_status()

        payload = resp.json()
        if not isinstance(payload, dict):
            raise DivingFishError(f"Expected dict from /chart_stats, got {type(payload).__name__}")
        return self.parse_stats(payload), resp.headers.get("ETag")

    def _record_to_score(
        self,
        record: dict[str, Any],
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None,
        is_b15_override: bool | None = None,
        in_b50: bool = False,
        synced_at: datetime,
    ) -> CanonicalScore | None:
        raw_song_id = record.get("song_id")
        if raw_song_id is None or _is_utage_id(raw_song_id):
            return None
        song_id = str(raw_song_id)
        chart_type = normalize_chart_type(str(record.get("type", "DX")))
        level_index = int(record.get("level_index", 0))
        if not (0 <= level_index <= 4):
            return None

        matched = _resolve_chart(song_id, chart_type, level_index, charts_by_source_id)
        chart_uid = (
            matched.chart_uid
            if matched is not None
            else make_chart_uid(song_id, chart_type, level_index)
        )

        # Strictly compute official_rating from official `ds` via calc_chart_rating.
        ds = matched.ds if matched is not None else float(record.get("ds") or 0.0)
        achievement = float(record.get("achievements") or 0.0)
        official_rating = calc_chart_rating(ds, achievement) if ds > 0 else 0

        is_b15 = (
            is_b15_override
            if is_b15_override is not None
            else (matched.is_new if matched is not None else False)
        )

        return CanonicalScore(
            chart_uid=chart_uid,
            achievement=achievement,
            dx_score=int(record.get("dxScore") or record.get("dx_score") or 0),
            fc=_optional_str(record.get("fc")),
            fs=_optional_str(record.get("fs")),
            official_rating=official_rating,
            source=self.name,
            synced_at=synced_at,
            is_b15=is_b15,
            in_b50=in_b50,
        )

    async def fetch_peer_bests(
        self,
        account: str,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch a public player's B50 via `POST /query/player` (`b50: True`)."""
        username = account.strip()
        if not username:
            raise ValueError("Diving-Fish username must not be empty")

        resp = await self._request(
            "POST",
            "/query/player",
            json_body={"username": username, "b50": True},
        )
        if resp.status_code in (400, 403, 404):
            detail = ""
            try:
                body = resp.json()
                detail = body.get("message") or body.get("msg") or ""
            except ValueError:
                detail = resp.text[:200]
            raise DivingFishError(
                f"Failed to query Diving-Fish player {username!r} (HTTP {resp.status_code}): "
                f"{detail or 'profile may be hidden or does not exist'}"
            )
        resp.raise_for_status()

        data = resp.json()
        charts_data = data.get("charts") or {}
        sd_records = charts_data.get("sd") or []  # B35 (old versions)
        dx_records = charts_data.get("dx") or []  # B15 (new version)
        now = datetime.now(timezone.utc)

        scores: list[CanonicalScore] = []
        for rec in sd_records:
            score = self._record_to_score(
                rec,
                charts_by_source_id=charts_by_source_id,
                is_b15_override=False,
                in_b50=True,
                synced_at=now,
            )
            if score is not None:
                scores.append(score)
        for rec in dx_records:
            score = self._record_to_score(
                rec,
                charts_by_source_id=charts_by_source_id,
                is_b15_override=True,
                in_b50=True,
                synced_at=now,
            )
            if score is not None:
                scores.append(score)

        resolved_username = _optional_str(data.get("username")) or username
        display_name = _optional_str(data.get("nickname")) or resolved_username
        return _build_snapshot_from_records(
            account_key=f"{self.name}:{resolved_username}",
            display_name=display_name,
            scores=scores,
            is_full_records=False,
            force_b50_flags=False,
        )

    async def fetch_player_snapshot(
        self,
        account: str | None = None,
        *,
        charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
        import_token: str | None = None,
        use_full_records: bool | None = None,
        **kwargs: Any,
    ) -> PlayerSnapshot:
        """Fetch full historical records with `Import-Token` or fall back to public B50."""
        req_user = (account or "").strip()
        default_user = (self.username or "").strip()
        username = req_user or default_user
        token = (import_token or self.import_token or "").strip()

        if use_full_records is None:
            if not token:
                should_use_full = False
            elif req_user and default_user and req_user.casefold() != default_user.casefold():
                # Never send the default owner's private Import-Token when querying another user.
                should_use_full = False
            elif req_user and not default_user:
                should_use_full = False
            else:
                should_use_full = True
        else:
            should_use_full = bool(use_full_records and token)

        if should_use_full:
            resp = await self._request(
                "GET",
                "/player/records",
                headers={"Import-Token": token},
            )
            if resp.status_code in (400, 401, 403):
                raise DivingFishError(
                    f"Failed to fetch Diving-Fish /player/records (HTTP {resp.status_code}): "
                    "check your DIVING_FISH_IMPORT_TOKEN"
                )
            resp.raise_for_status()

            data = resp.json()
            records = data.get("records") or []
            now = datetime.now(timezone.utc)

            best_by_uid: dict[str, CanonicalScore] = {}
            for rec in records:
                score = self._record_to_score(
                    rec,
                    charts_by_source_id=charts_by_source_id,
                    is_b15_override=None,
                    in_b50=False,
                    synced_at=now,
                )
                if score is None:
                    continue
                existing = best_by_uid.get(score.chart_uid)
                if existing is None or (score.achievement, score.dx_score) > (
                    existing.achievement,
                    existing.dx_score,
                ):
                    best_by_uid[score.chart_uid] = score

            resolved_username = _optional_str(data.get("username")) or username or "token_user"
            display_name = _optional_str(data.get("nickname")) or resolved_username
            return _build_snapshot_from_records(
                account_key=f"{self.name}:{resolved_username}",
                display_name=display_name,
                scores=list(best_by_uid.values()),
                is_full_records=True,
                force_b50_flags=True,
            )

        if not username:
            raise ValueError(
                "Provide either a Diving-Fish username or import_token to fetch player scores."
            )
        return await self.fetch_peer_bests(
            username,
            charts_by_source_id=charts_by_source_id,
        )


__all__ = [
    "DEFAULT_BASE_URL",
    "DivingFishAdapter",
    "DivingFishError",
    "is_utage_song",
    "normalize_chart_type",
]
