"""SQLite persistence layer for catalogs, player snapshots, peers, prefs, and playlists."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from maimai_recommender_mcp.constants import B15_SIZE, B35_SIZE
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartNotes,
    PeerGroupMember,
    PlayerSnapshot,
    Playlist,
    UserPrefs,
)


@dataclass(frozen=True)
class CacheMeta:
    """Metadata row controlling catalog/stats/tags cache expiration and ETag reuse."""

    key: str
    etag: str | None
    updated_at: float
    ttl_sec: int


@dataclass(frozen=True)
class CoverCacheEntry:
    """Metadata row for cached song jackets and negative 404 entries."""

    cover_key: str
    status: str
    file_path: str | None
    updated_at: float
    ttl_sec: int


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cache_meta (
    key TEXT PRIMARY KEY,
    etag TEXT,
    updated_at REAL NOT NULL,
    ttl_sec INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS charts (
    chart_uid TEXT PRIMARY KEY,
    df_song_id TEXT,
    lxns_song_id TEXT,
    title TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    chart_type TEXT NOT NULL,
    level_index INTEGER NOT NULL,
    ds REAL NOT NULL,
    fit_diff REAL,
    is_new INTEGER NOT NULL DEFAULT 0,
    bpm REAL,
    notes_json TEXT NOT NULL DEFAULT '[0,0,0,0,0]',
    global_avg REAL,
    std_dev REAL,
    cnt INTEGER NOT NULL DEFAULT 0,
    sss_rate REAL,
    sssp_rate REAL,
    dist_json TEXT,
    is_utage INTEGER NOT NULL DEFAULT 0,
    is_removed INTEGER NOT NULL DEFAULT 0,
    tags_json TEXT NOT NULL DEFAULT '[]',
    source_ids_json TEXT NOT NULL DEFAULT '{}',
    artist TEXT,
    genre TEXT,
    version TEXT,
    charter TEXT,
    level_label TEXT
);

CREATE INDEX IF NOT EXISTS idx_charts_ds ON charts(ds);
CREATE INDEX IF NOT EXISTS idx_charts_type_level ON charts(chart_type, level_index);
CREATE INDEX IF NOT EXISTS idx_charts_is_new ON charts(is_new);

CREATE TABLE IF NOT EXISTS player_meta (
    account_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    display_name TEXT,
    total_rating INTEGER NOT NULL DEFAULT 0,
    b35_rating INTEGER NOT NULL DEFAULT 0,
    b15_rating INTEGER NOT NULL DEFAULT 0,
    b35_floor INTEGER NOT NULL DEFAULT 0,
    b15_floor INTEGER NOT NULL DEFAULT 0,
    is_full_records INTEGER NOT NULL DEFAULT 0,
    synced_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS player_scores (
    account_key TEXT NOT NULL,
    chart_uid TEXT NOT NULL,
    achievement REAL NOT NULL,
    dx_score INTEGER NOT NULL DEFAULT 0,
    rating INTEGER NOT NULL DEFAULT 0,
    fc TEXT,
    fs TEXT,
    is_b15 INTEGER NOT NULL DEFAULT 0,
    in_b50 INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'diving_fish',
    updated_at REAL NOT NULL,
    PRIMARY KEY (account_key, chart_uid)
);

CREATE INDEX IF NOT EXISTS idx_player_scores_account ON player_scores(account_key);

CREATE TABLE IF NOT EXISTS peer_groups (
    peer_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    last_rating INTEGER,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS peer_bests (
    peer_id TEXT NOT NULL,
    chart_uid TEXT NOT NULL,
    achievement REAL NOT NULL,
    rating INTEGER NOT NULL DEFAULT 0,
    is_b15 INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (peer_id, chart_uid),
    FOREIGN KEY (peer_id) REFERENCES peer_groups(peer_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_peer_bests_chart ON peer_bests(chart_uid);

CREATE TABLE IF NOT EXISTS user_prefs (
    account_key TEXT PRIMARY KEY,
    blocked_charts_json TEXT NOT NULL DEFAULT '[]',
    blocked_tags_json TEXT NOT NULL DEFAULT '[]',
    custom_params_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS playlists (
    id TEXT PRIMARY KEY,
    account_key TEXT NOT NULL,
    name TEXT NOT NULL,
    chart_uids_json TEXT NOT NULL DEFAULT '[]',
    status_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_playlists_account ON playlists(account_key);

CREATE TABLE IF NOT EXISTS cover_cache (
    cover_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    file_path TEXT,
    updated_at REAL NOT NULL,
    ttl_sec INTEGER NOT NULL
);
"""


def _dt_to_ts(value: datetime | None) -> float | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _ts_to_dt(value: float | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


class SQLiteStore:
    """Lightweight offline SQLite persistence store for `maimai-recommender-mcp`."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA busy_timeout = 5000;")
        if self.db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL;")
        self.init_schema()
        if self.db_path != ":memory:" and os.name == "posix":
            os.chmod(self.db_path, 0o600)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(self.db_path + suffix)
                if sidecar.exists():
                    os.chmod(sidecar, 0o600)

    def init_schema(self) -> None:
        """Create all required tables/indexes and run idempotent column migrations."""
        self._conn.executescript(_SCHEMA_SQL)
        existing_cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(charts)").fetchall()
        }
        if "dist_json" not in existing_cols:
            self._conn.execute("ALTER TABLE charts ADD COLUMN dist_json TEXT;")
        if "is_utage" not in existing_cols:
            self._conn.execute(
                "ALTER TABLE charts ADD COLUMN is_utage INTEGER NOT NULL DEFAULT 0;"
            )
        if "is_removed" not in existing_cols:
            self._conn.execute(
                "ALTER TABLE charts ADD COLUMN is_removed INTEGER NOT NULL DEFAULT 0;"
            )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_charts_removed ON charts(is_removed);"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SQLiteStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Cache metadata
    # ------------------------------------------------------------------

    def get_cache_meta(self, key: str) -> CacheMeta | None:
        row = self._conn.execute(
            "SELECT key, etag, updated_at, ttl_sec FROM cache_meta WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return CacheMeta(
            key=row["key"],
            etag=row["etag"],
            updated_at=float(row["updated_at"]),
            ttl_sec=int(row["ttl_sec"]),
        )

    def set_cache_meta(
        self,
        key: str,
        *,
        etag: str | None = None,
        ttl_sec: int,
        updated_at: float | None = None,
    ) -> None:
        ts = time.time() if updated_at is None else float(updated_at)
        self._conn.execute(
            """
            INSERT INTO cache_meta (key, etag, updated_at, ttl_sec)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                etag = excluded.etag,
                updated_at = excluded.updated_at,
                ttl_sec = excluded.ttl_sec
            """,
            (key, etag, ts, int(ttl_sec)),
        )
        self._conn.commit()

    def is_cache_fresh(self, key: str, *, now: float | None = None) -> bool:
        meta = self.get_cache_meta(key)
        if meta is None:
            return False
        current = time.time() if now is None else float(now)
        return (current - meta.updated_at) < meta.ttl_sec

    # ------------------------------------------------------------------
    # Cover jacket cache & negative cache (404 TTL)
    # ------------------------------------------------------------------

    def get_cover_cache(self, cover_key: str) -> CoverCacheEntry | None:
        row = self._conn.execute(
            "SELECT cover_key, status, file_path, updated_at, ttl_sec FROM cover_cache WHERE cover_key = ?",
            (cover_key,),
        ).fetchone()
        if row is None:
            return None
        return CoverCacheEntry(
            cover_key=str(row["cover_key"]),
            status=str(row["status"]),
            file_path=str(row["file_path"]) if row["file_path"] is not None else None,
            updated_at=float(row["updated_at"]),
            ttl_sec=int(row["ttl_sec"]),
        )

    def set_cover_cache(
        self,
        cover_key: str,
        *,
        status: str,
        file_path: str | None = None,
        ttl_sec: int,
        updated_at: float | None = None,
    ) -> None:
        if status not in ("ok", "not_found"):
            raise ValueError(f"Invalid cover_cache status: {status!r} (expected 'ok' or 'not_found')")
        ts = time.time() if updated_at is None else float(updated_at)
        self._conn.execute(
            """
            INSERT INTO cover_cache (cover_key, status, file_path, updated_at, ttl_sec)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cover_key) DO UPDATE SET
                status = excluded.status,
                file_path = excluded.file_path,
                updated_at = excluded.updated_at,
                ttl_sec = excluded.ttl_sec
            """,
            (cover_key, status, file_path, ts, int(ttl_sec)),
        )
        self._conn.commit()

    def is_cover_negative_cached(self, cover_key: str, *, now: float | None = None) -> bool:
        entry = self.get_cover_cache(cover_key)
        if entry is None or entry.status != "not_found":
            return False
        current = time.time() if now is None else float(now)
        return (current - entry.updated_at) < entry.ttl_sec

    # ------------------------------------------------------------------
    # Canonical charts catalog
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_chart(row: sqlite3.Row) -> CanonicalChart:
        raw_notes = json.loads(row["notes_json"])
        notes = ChartNotes.from_raw_list(raw_notes)
        source_ids: dict[str, str] = json.loads(row["source_ids_json"] or "{}")
        if row["df_song_id"] and "diving_fish" not in source_ids:
            source_ids["diving_fish"] = str(row["df_song_id"])
        if row["lxns_song_id"] and "lxns" not in source_ids:
            source_ids["lxns"] = str(row["lxns_song_id"])
        raw_dist = row["dist_json"]
        dist = json.loads(raw_dist) if raw_dist else None
        return CanonicalChart(
            chart_uid=row["chart_uid"],
            title=row["title"],
            aliases=json.loads(row["aliases_json"] or "[]"),
            chart_type=row["chart_type"],
            level_index=int(row["level_index"]),
            ds=float(row["ds"]),
            fit_diff=float(row["fit_diff"]) if row["fit_diff"] is not None else None,
            is_new=bool(row["is_new"]),
            is_utage=bool(row["is_utage"]),
            is_removed=bool(row["is_removed"]),
            bpm=float(row["bpm"]) if row["bpm"] is not None else None,
            notes=notes,
            global_avg=float(row["global_avg"]) if row["global_avg"] is not None else None,
            std_dev=float(row["std_dev"]) if row["std_dev"] is not None else None,
            cnt=int(row["cnt"]),
            sss_rate=float(row["sss_rate"]) if row["sss_rate"] is not None else None,
            sssp_rate=float(row["sssp_rate"]) if row["sssp_rate"] is not None else None,
            dist=dist,
            tags=json.loads(row["tags_json"] or "[]"),
            source_ids=source_ids,
            artist=row["artist"],
            genre=row["genre"],
            version=row["version"],
            charter=row["charter"],
            level_label=row["level_label"],
        )

    def upsert_charts(self, charts: Sequence[CanonicalChart]) -> int:
        if not charts:
            return 0
        rows = [
            (
                c.chart_uid,
                c.source_ids.get("diving_fish"),
                c.source_ids.get("lxns"),
                c.title,
                _json_dumps(c.aliases),
                c.chart_type,
                c.level_index,
                c.ds,
                c.fit_diff,
                1 if c.is_new else 0,
                1 if c.is_utage else 0,
                1 if c.is_removed else 0,
                c.bpm,
                _json_dumps(c.notes.to_list()),
                c.global_avg,
                c.std_dev,
                c.cnt,
                c.sss_rate,
                c.sssp_rate,
                _json_dumps(c.dist) if c.dist is not None else None,
                _json_dumps(c.tags),
                _json_dumps(c.source_ids),
                c.artist,
                c.genre,
                c.version,
                c.charter,
                c.level_label,
            )
            for c in charts
        ]
        with self._conn:
            self._conn.executemany(
                """
                INSERT INTO charts (
                    chart_uid, df_song_id, lxns_song_id, title, aliases_json,
                    chart_type, level_index, ds, fit_diff, is_new, is_utage, is_removed, bpm,
                    notes_json, global_avg, std_dev, cnt, sss_rate, sssp_rate, dist_json,
                    tags_json, source_ids_json, artist, genre, version, charter, level_label
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chart_uid) DO UPDATE SET
                    df_song_id = excluded.df_song_id,
                    lxns_song_id = excluded.lxns_song_id,
                    title = excluded.title,
                    aliases_json = excluded.aliases_json,
                    chart_type = excluded.chart_type,
                    level_index = excluded.level_index,
                    ds = excluded.ds,
                    fit_diff = excluded.fit_diff,
                    is_new = excluded.is_new,
                    is_utage = excluded.is_utage,
                    is_removed = excluded.is_removed,
                    bpm = excluded.bpm,
                    notes_json = excluded.notes_json,
                    global_avg = excluded.global_avg,
                    std_dev = excluded.std_dev,
                    cnt = excluded.cnt,
                    sss_rate = excluded.sss_rate,
                    sssp_rate = excluded.sssp_rate,
                    dist_json = excluded.dist_json,
                    tags_json = excluded.tags_json,
                    source_ids_json = excluded.source_ids_json,
                    artist = excluded.artist,
                    genre = excluded.genre,
                    version = excluded.version,
                    charter = excluded.charter,
                    level_label = excluded.level_label
                """,
                rows,
            )
        return len(rows)

    def mark_missing_charts_removed(self, active_chart_uids: Sequence[str]) -> int:
        """Soft-delete charts absent from `active_chart_uids` (no-op if empty to prevent wipes)."""
        active_set = set(active_chart_uids)
        if not active_set:
            return 0
        rows = self._conn.execute(
            "SELECT chart_uid FROM charts WHERE is_removed = 0"
        ).fetchall()
        missing = [(str(r[0]),) for r in rows if str(r[0]) not in active_set]
        if not missing:
            return 0
        with self._conn:
            self._conn.executemany(
                "UPDATE charts SET is_removed = 1 WHERE chart_uid = ?",
                missing,
            )
        return len(missing)

    def list_available_tags(self) -> list[str]:
        """Return sorted distinct DXRating/community tags from active non-utage charts."""
        rows = self._conn.execute(
            "SELECT tags_json FROM charts WHERE is_removed = 0 AND is_utage = 0"
        ).fetchall()
        tags: set[str] = set()
        for r in rows:
            raw = r[0]
            if not raw:
                continue
            for tag in json.loads(raw):
                clean = str(tag).strip()
                if clean:
                    tags.add(clean)
        return sorted(tags)

    def get_chart(self, chart_uid: str) -> CanonicalChart | None:
        row = self._conn.execute(
            "SELECT * FROM charts WHERE chart_uid = ?",
            (chart_uid,),
        ).fetchone()
        return self._row_to_chart(row) if row is not None else None

    def get_charts(
        self,
        *,
        ds_min: float | None = None,
        ds_max: float | None = None,
        is_new: bool | None = None,
        min_cnt: int = 0,
        include_removed: bool = False,
        include_utage: bool = False,
    ) -> list[CanonicalChart]:
        clauses: list[str] = ["cnt >= ?"]
        params: list[Any] = [int(min_cnt)]
        if not include_removed:
            clauses.append("is_removed = 0")
        if not include_utage:
            clauses.append("is_utage = 0")
        if ds_min is not None:
            clauses.append("ds >= ?")
            params.append(float(ds_min))
        if ds_max is not None:
            clauses.append("ds <= ?")
            params.append(float(ds_max))
        if is_new is not None:
            clauses.append("is_new = ?")
            params.append(1 if is_new else 0)
        where_sql = " AND ".join(clauses)
        rows = self._conn.execute(
            f"SELECT * FROM charts WHERE {where_sql} ORDER BY ds DESC, chart_uid ASC",
            params,
        ).fetchall()
        return [self._row_to_chart(r) for r in rows]

    def search_charts(
        self,
        query: str,
        *,
        level_index: int | None = None,
        limit: int = 20,
        include_removed: bool = False,
    ) -> list[CanonicalChart]:
        q = query.strip()
        if not q:
            return []
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        removed_clause = "" if include_removed else "AND is_removed = 0"
        level_clause = ""
        if level_index is not None:
            level_clause = "AND level_index = ?"
        rows = self._conn.execute(
            f"""
            SELECT * FROM charts
            WHERE (
                chart_uid = ?
                OR df_song_id = ?
                OR lxns_song_id = ?
                OR EXISTS (
                    SELECT 1 FROM json_each(source_ids_json)
                    WHERE CAST(value AS TEXT) = ?
                )
                OR title LIKE ? ESCAPE '\\' COLLATE NOCASE
                OR aliases_json LIKE ? ESCAPE '\\' COLLATE NOCASE
            )
            {removed_clause}
            {level_clause}
            ORDER BY
                CASE WHEN chart_uid = ? THEN 0
                     WHEN df_song_id = ? OR lxns_song_id = ? OR EXISTS (
                         SELECT 1 FROM json_each(source_ids_json)
                         WHERE CAST(value AS TEXT) = ?
                     ) THEN 1
                     WHEN LOWER(title) = LOWER(?) THEN 2
                     ELSE 3
                END,
                CASE level_index
                    WHEN 3 THEN 0
                    WHEN 4 THEN 1
                    WHEN 2 THEN 2
                    WHEN 1 THEN 3
                    ELSE 4
                END ASC,
                ds DESC
            LIMIT ?
            """,
            [q, q, q, q, like, like]
            + ([int(level_index)] if level_index is not None else [])
            + [q, q, q, q, q, int(limit)],
        ).fetchall()
        return [self._row_to_chart(r) for r in rows]

    def count_charts(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM charts").fetchone()
        return int(row[0]) if row is not None else 0

    # ------------------------------------------------------------------
    # Player snapshots & offline scores
    # ------------------------------------------------------------------

    def save_player_snapshot(
        self,
        snapshot: PlayerSnapshot,
        *,
        replace: bool = True,
    ) -> int:
        """Persist a player's latest snapshot and scores atomically for offline use."""
        b35_set = set(snapshot.b35_uids)
        b15_set = set(snapshot.b15_uids)
        b50_set = b35_set | b15_set
        synced_ts = _dt_to_ts(snapshot.synced_at) or time.time()

        score_rows = [
            (
                snapshot.account_key,
                s.chart_uid,
                float(s.achievement),
                int(s.dx_score),
                int(s.official_rating),
                s.fc,
                s.fs,
                1 if (s.is_b15 or s.chart_uid in b15_set) else 0,
                1 if (s.in_b50 or s.chart_uid in b50_set) else 0,
                s.source or snapshot.source,
                _dt_to_ts(s.synced_at) or synced_ts,
            )
            for s in snapshot.scores
        ]

        with self._conn:
            if replace:
                self._conn.execute(
                    "DELETE FROM player_scores WHERE account_key = ?",
                    (snapshot.account_key,),
                )
            self._conn.execute(
                """
                INSERT INTO player_meta (
                    account_key, source, display_name, total_rating,
                    b35_rating, b15_rating, b35_floor, b15_floor,
                    is_full_records, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_key) DO UPDATE SET
                    source = excluded.source,
                    display_name = excluded.display_name,
                    total_rating = excluded.total_rating,
                    b35_rating = excluded.b35_rating,
                    b15_rating = excluded.b15_rating,
                    b35_floor = excluded.b35_floor,
                    b15_floor = excluded.b15_floor,
                    is_full_records = excluded.is_full_records,
                    synced_at = excluded.synced_at
                """,
                (
                    snapshot.account_key,
                    snapshot.source,
                    snapshot.display_name,
                    int(snapshot.total_rating),
                    int(snapshot.b35_rating),
                    int(snapshot.b15_rating),
                    int(snapshot.b35_floor),
                    int(snapshot.b15_floor),
                    1 if snapshot.is_full_records else 0,
                    synced_ts,
                ),
            )
            if score_rows:
                self._conn.executemany(
                    """
                    INSERT INTO player_scores (
                        account_key, chart_uid, achievement, dx_score, rating,
                        fc, fs, is_b15, in_b50, source, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_key, chart_uid) DO UPDATE SET
                        achievement = excluded.achievement,
                        dx_score = excluded.dx_score,
                        rating = excluded.rating,
                        fc = excluded.fc,
                        fs = excluded.fs,
                        is_b15 = excluded.is_b15,
                        in_b50 = excluded.in_b50,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    score_rows,
                )
        return len(score_rows)

    def get_player_scores(self, account_key: str) -> list[CanonicalScore]:
        rows = self._conn.execute(
            """
            SELECT chart_uid, achievement, dx_score, rating, fc, fs,
                   is_b15, in_b50, source, updated_at
            FROM player_scores
            WHERE account_key = ?
            ORDER BY rating DESC, achievement DESC
            """,
            (account_key,),
        ).fetchall()
        return [
            CanonicalScore(
                chart_uid=r["chart_uid"],
                achievement=float(r["achievement"]),
                dx_score=int(r["dx_score"]),
                official_rating=int(r["rating"]),
                fc=r["fc"],
                fs=r["fs"],
                is_b15=bool(r["is_b15"]),
                in_b50=bool(r["in_b50"]),
                source=r["source"],
                synced_at=_ts_to_dt(r["updated_at"]) or datetime.now(timezone.utc),
            )
            for r in rows
        ]

    def load_player_snapshot(self, account_key: str) -> PlayerSnapshot | None:
        meta = self._conn.execute(
            "SELECT * FROM player_meta WHERE account_key = ?",
            (account_key,),
        ).fetchone()
        scores = self.get_player_scores(account_key)
        if meta is None and not scores:
            return None

        b35_uids = [s.chart_uid for s in scores if s.in_b50 and not s.is_b15]
        b15_uids = [s.chart_uid for s in scores if s.in_b50 and s.is_b15]

        if meta is not None:
            return PlayerSnapshot(
                account_key=meta["account_key"],
                source=meta["source"],
                display_name=meta["display_name"],
                total_rating=int(meta["total_rating"]),
                b35_rating=int(meta["b35_rating"]),
                b15_rating=int(meta["b15_rating"]),
                b35_floor=int(meta["b35_floor"]),
                b15_floor=int(meta["b15_floor"]),
                scores=scores,
                b35_uids=b35_uids,
                b15_uids=b15_uids,
                is_full_records=bool(meta["is_full_records"]),
                synced_at=_ts_to_dt(meta["synced_at"]) or datetime.now(timezone.utc),
            )

        b35_scores = sorted(
            (s.official_rating for s in scores if s.in_b50 and not s.is_b15),
            reverse=True,
        )[:B35_SIZE]
        b15_scores = sorted(
            (s.official_rating for s in scores if s.in_b50 and s.is_b15),
            reverse=True,
        )[:B15_SIZE]
        b35_sum = sum(b35_scores)
        b15_sum = sum(b15_scores)
        return PlayerSnapshot(
            account_key=account_key,
            source=scores[0].source,
            total_rating=b35_sum + b15_sum,
            b35_rating=b35_sum,
            b15_rating=b15_sum,
            b35_floor=b35_scores[-1] if b35_scores else 0,
            b15_floor=b15_scores[-1] if b15_scores else 0,
            scores=scores,
            b35_uids=b35_uids,
            b15_uids=b15_uids,
            synced_at=scores[0].synced_at,
        )

    def list_accounts(self) -> list[str]:
        rows = self._conn.execute(
            """
            SELECT account_key FROM player_meta
            UNION
            SELECT DISTINCT account_key FROM player_scores
            ORDER BY account_key ASC
            """
        ).fetchall()
        return [str(r[0]) for r in rows]

    # ------------------------------------------------------------------
    # L2 peer groups & B50 snapshots
    # ------------------------------------------------------------------

    def add_peer(self, peer: PeerGroupMember) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO peer_groups (peer_id, provider, account, note, last_rating, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(peer_id) DO UPDATE SET
                    provider = excluded.provider,
                    account = excluded.account,
                    note = excluded.note,
                    last_rating = excluded.last_rating,
                    updated_at = excluded.updated_at
                """,
                (
                    peer.peer_id,
                    peer.provider,
                    peer.account,
                    peer.note,
                    peer.last_rating,
                    _dt_to_ts(peer.updated_at),
                ),
            )

    def remove_peer(self, peer_id: str) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM peer_groups WHERE peer_id = ?",
                (peer_id,),
            )
            return cursor.rowcount > 0

    def list_peers(self) -> list[PeerGroupMember]:
        rows = self._conn.execute(
            "SELECT * FROM peer_groups ORDER BY peer_id ASC"
        ).fetchall()
        return [
            PeerGroupMember(
                peer_id=r["peer_id"],
                provider=r["provider"],
                account=r["account"],
                note=r["note"],
                last_rating=int(r["last_rating"]) if r["last_rating"] is not None else None,
                updated_at=_ts_to_dt(r["updated_at"]),
            )
            for r in rows
        ]

    def save_peer_bests(
        self,
        peer_id: str,
        scores: Sequence[CanonicalScore],
        *,
        last_rating: int | None = None,
    ) -> int:
        now = time.time()
        rows = [
            (
                peer_id,
                s.chart_uid,
                float(s.achievement),
                int(s.official_rating),
                1 if s.is_b15 else 0,
            )
            for s in scores
        ]
        with self._conn:
            self._conn.execute("DELETE FROM peer_bests WHERE peer_id = ?", (peer_id,))
            if rows:
                self._conn.executemany(
                    """
                    INSERT INTO peer_bests (peer_id, chart_uid, achievement, rating, is_b15)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            self._conn.execute(
                "UPDATE peer_groups SET last_rating = ?, updated_at = ? WHERE peer_id = ?",
                (last_rating, now, peer_id),
            )
        return len(rows)

    def get_peer_bests(self, peer_id: str | None = None) -> dict[str, list[CanonicalScore]]:
        if peer_id is not None:
            rows = self._conn.execute(
                """
                SELECT b.peer_id, b.chart_uid, b.achievement, b.rating, b.is_b15,
                       g.provider, g.updated_at
                FROM peer_bests b
                JOIN peer_groups g ON g.peer_id = b.peer_id
                WHERE b.peer_id = ?
                ORDER BY b.rating DESC
                """,
                (peer_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT b.peer_id, b.chart_uid, b.achievement, b.rating, b.is_b15,
                       g.provider, g.updated_at
                FROM peer_bests b
                JOIN peer_groups g ON g.peer_id = b.peer_id
                ORDER BY b.peer_id ASC, b.rating DESC
                """
            ).fetchall()

        grouped: dict[str, list[CanonicalScore]] = {}
        for r in rows:
            grouped.setdefault(r["peer_id"], []).append(
                CanonicalScore(
                    chart_uid=r["chart_uid"],
                    achievement=float(r["achievement"]),
                    official_rating=int(r["rating"]),
                    is_b15=bool(r["is_b15"]),
                    in_b50=True,
                    source=r["provider"],
                    synced_at=_ts_to_dt(r["updated_at"]) or datetime.now(timezone.utc),
                )
            )
        return grouped

    # ------------------------------------------------------------------
    # User preferences (blacklists & recommender tuning)
    # ------------------------------------------------------------------

    def get_user_prefs(self, account_key: str) -> UserPrefs:
        row = self._conn.execute(
            "SELECT * FROM user_prefs WHERE account_key = ?",
            (account_key,),
        ).fetchone()
        if row is None:
            return UserPrefs(account_key=account_key)
        return UserPrefs(
            account_key=row["account_key"],
            blocked_charts=json.loads(row["blocked_charts_json"] or "[]"),
            blocked_tags=json.loads(row["blocked_tags_json"] or "[]"),
            custom_params=json.loads(row["custom_params_json"] or "{}"),
        )

    def save_user_prefs(self, prefs: UserPrefs) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO user_prefs (
                    account_key, blocked_charts_json, blocked_tags_json, custom_params_json
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(account_key) DO UPDATE SET
                    blocked_charts_json = excluded.blocked_charts_json,
                    blocked_tags_json = excluded.blocked_tags_json,
                    custom_params_json = excluded.custom_params_json
                """,
                (
                    prefs.account_key,
                    _json_dumps(prefs.blocked_charts),
                    _json_dumps(prefs.blocked_tags),
                    _json_dumps(prefs.custom_params),
                ),
            )

    # ------------------------------------------------------------------
    # Playlists
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_playlist(row: sqlite3.Row) -> Playlist:
        return Playlist(
            id=row["id"],
            account_key=row["account_key"],
            name=row["name"],
            chart_uids=json.loads(row["chart_uids_json"] or "[]"),
            status=json.loads(row["status_json"] or "{}"),
            created_at=_ts_to_dt(row["created_at"]) or datetime.now(timezone.utc),
        )

    def save_playlist(self, playlist: Playlist) -> None:
        created_ts = _dt_to_ts(playlist.created_at) or time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO playlists (
                    id, account_key, name, chart_uids_json, status_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    account_key = excluded.account_key,
                    name = excluded.name,
                    chart_uids_json = excluded.chart_uids_json,
                    status_json = excluded.status_json,
                    created_at = excluded.created_at
                """,
                (
                    playlist.id,
                    playlist.account_key,
                    playlist.name,
                    _json_dumps(playlist.chart_uids),
                    _json_dumps(playlist.status),
                    created_ts,
                ),
            )

    def get_playlist(self, playlist_id: str) -> Playlist | None:
        row = self._conn.execute(
            "SELECT * FROM playlists WHERE id = ?",
            (playlist_id,),
        ).fetchone()
        return self._row_to_playlist(row) if row is not None else None

    def list_playlists(self, account_key: str | None = None) -> list[Playlist]:
        if account_key is not None:
            rows = self._conn.execute(
                "SELECT * FROM playlists WHERE account_key = ? ORDER BY created_at DESC",
                (account_key,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM playlists ORDER BY created_at DESC"
            ).fetchall()
        return [self._row_to_playlist(r) for r in rows]

    def delete_playlist(self, playlist_id: str) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM playlists WHERE id = ?",
                (playlist_id,),
            )
            return cursor.rowcount > 0


__all__ = ["CacheMeta", "CoverCacheEntry", "SQLiteStore"]
