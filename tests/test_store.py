"""Tests for SQLiteStore, Canonical Schema, Config, and AdapterRegistry."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from maimai_recommender_mcp.adapters.base import (
    AdapterRegistry,
    CatalogAdapter,
    ChartStatsPayload,
    ChartTagsPayload,
    ScoreAdapter,
    StatsAdapter,
    TagAdapter,
)
from maimai_recommender_mcp.config import Settings
from maimai_recommender_mcp.data.store import SQLiteStore
from maimai_recommender_mcp.schema import (
    CanonicalChart,
    CanonicalScore,
    ChartNotes,
    PeerGroupMember,
    PlayerSnapshot,
    Playlist,
    UserPrefs,
    make_chart_uid,
)


def _sample_charts() -> list[CanonicalChart]:
    return [
        CanonicalChart(
            chart_uid=make_chart_uid("834", "sd", 3),
            title="PANDORA PARADOXXX",
            aliases=["潘多拉", "白潘"],
            chart_type="sd",
            level_index=3,
            ds=14.9,
            fit_diff=14.85,
            is_new=False,
            bpm=160.0,
            notes=ChartNotes.from_raw_list([800, 100, 150, 50]),
            global_avg=98.2,
            std_dev=1.5,
            cnt=12000,
            sss_rate=0.12,
            sssp_rate=0.03,
            tags=["耐力", "底力"],
            source_ids={"diving_fish": "834", "lxns": "834"},
            artist="削除",
            genre="舞萌",
            version="FiNALE",
            charter="某谱师",
            level_label="14+",
        ),
        CanonicalChart(
            chart_uid=make_chart_uid("11623", "dx", 3),
            title="Test New DX Song",
            aliases=["测试新歌"],
            chart_type="dx",
            level_index=3,
            ds=13.7,
            fit_diff=13.42,
            is_new=True,
            bpm=185.0,
            notes=ChartNotes.from_raw_list([400, 60, 120, 100, 20]),
            global_avg=99.95,
            std_dev=0.85,
            cnt=8500,
            sss_rate=0.65,
            sssp_rate=0.42,
            tags=["星星", "滑键"],
            source_ids={"diving_fish": "11623"},
        ),
    ]


def test_chart_notes_normalization() -> None:
    sd = ChartNotes.from_raw_list([400, 50, 100, 50])
    assert sd.touch == 0
    assert sd.break_ == 50
    assert sd.total_notes == 600
    assert sd.tap_ratio == pytest.approx(400 / 600)
    assert sd.hold_touch_ratio == pytest.approx(50 / 600)
    assert sd.break_ratio == pytest.approx(50 / 600)
    assert sd.to_list() == [400, 50, 100, 0, 50]

    dx = ChartNotes.from_raw_list([300, 100, 100, 200, 100])
    assert dx.total_notes == 800
    assert dx.touch_ratio == pytest.approx(200 / 800)
    assert dx.hold_touch_ratio == pytest.approx(300 / 800)
    assert dx.slide_ratio == pytest.approx(100 / 800)

    empty = ChartNotes.from_raw_list([])
    assert empty.total_notes == 0
    assert empty.tap_ratio == 0.0

    with pytest.raises(ValueError):
        ChartNotes.from_raw_list([1, 2, 3])


def test_cache_meta_freshness() -> None:
    with SQLiteStore(":memory:") as store:
        assert store.get_cache_meta("df_catalog") is None
        assert store.is_cache_fresh("df_catalog") is False

        store.set_cache_meta("df_catalog", etag='"abc123"', ttl_sec=3600, updated_at=1000.0)
        meta = store.get_cache_meta("df_catalog")
        assert meta is not None
        assert meta.etag == '"abc123"'
        assert meta.ttl_sec == 3600
        assert store.is_cache_fresh("df_catalog", now=4599.0) is True
        assert store.is_cache_fresh("df_catalog", now=4600.0) is False


def test_charts_crud_and_search() -> None:
    charts = _sample_charts()
    with SQLiteStore(":memory:") as store:
        assert store.upsert_charts(charts) == 2
        assert store.count_charts() == 2

        fetched = store.get_chart("834:sd:3")
        assert fetched is not None
        assert fetched.title == "PANDORA PARADOXXX"
        assert fetched.notes.total_notes == 1100
        assert fetched.source_ids == {"diving_fish": "834", "lxns": "834"}
        assert fetched.inflate_bonus == pytest.approx(0.05)
        assert fetched.difficulty_name == "MASTER"
        assert fetched.pool_name == "b35"

        new_only = store.get_charts(is_new=True)
        assert [c.chart_uid for c in new_only] == ["11623:dx:3"]

        by_ds = store.get_charts(ds_min=13.5, ds_max=14.0, min_cnt=1000)
        assert [c.chart_uid for c in by_ds] == ["11623:dx:3"]

        assert [c.chart_uid for c in store.search_charts("潘多拉")] == ["834:sd:3"]
        assert [c.chart_uid for c in store.search_charts("11623")] == ["11623:dx:3"]
        assert [c.chart_uid for c in store.search_charts("test new", level_index=3)] == [
            "11623:dx:3"
        ]
        assert store.search_charts("test new", level_index=4) == []


def test_player_snapshot_offline_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "maimai.db"
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    snapshot = PlayerSnapshot(
        account_key="diving_fish:alice",
        source="diving_fish",
        display_name="Alice",
        total_rating=14500,
        b35_rating=10200,
        b15_rating=4300,
        b35_floor=291,
        b15_floor=286,
        scores=[
            CanonicalScore(
                chart_uid="834:sd:3",
                achievement=100.28,
                dx_score=2800,
                fc="fc",
                fs="fs",
                official_rating=296,
                source="diving_fish",
                synced_at=now,
                is_b15=False,
                in_b50=True,
            ),
            CanonicalScore(
                chart_uid="11623:dx:3",
                achievement=100.52,
                dx_score=1900,
                fc="ap",
                official_rating=308,
                source="diving_fish",
                synced_at=now,
                is_b15=True,
                in_b50=True,
            ),
        ],
        b35_uids=["834:sd:3"],
        b15_uids=["11623:dx:3"],
        is_full_records=True,
        synced_at=now,
    )

    with SQLiteStore(db_path) as store:
        assert store.save_player_snapshot(snapshot) == 2

    # Reopen from disk to verify offline persistence.
    with SQLiteStore(db_path) as store:
        assert store.list_accounts() == ["diving_fish:alice"]
        loaded = store.load_player_snapshot("diving_fish:alice")
        assert loaded is not None
        assert loaded.display_name == "Alice"
        assert loaded.total_rating == 14500
        assert loaded.b35_floor == 291
        assert loaded.b15_floor == 286
        assert loaded.is_full_records is True
        assert loaded.b35_uids == ["834:sd:3"]
        assert loaded.b15_uids == ["11623:dx:3"]
        assert len(loaded.scores) == 2

        # Replacing with a new snapshot drops stale scores.
        replaced = snapshot.model_copy(update={"scores": [snapshot.scores[1]], "b35_uids": []})
        store.save_player_snapshot(replaced, replace=True)
        reloaded = store.load_player_snapshot("diving_fish:alice")
        assert reloaded is not None
        assert [s.chart_uid for s in reloaded.scores] == ["11623:dx:3"]


def test_peers_prefs_and_playlists() -> None:
    with SQLiteStore(":memory:") as store:
        peer = PeerGroupMember(
            peer_id="df:bob",
            provider="diving_fish",
            account="bob",
            note="同分段群友",
            last_rating=14600,
        )
        store.add_peer(peer)
        assert [p.peer_id for p in store.list_peers()] == ["df:bob"]

        store.save_peer_bests(
            "df:bob",
            [
                CanonicalScore(
                    chart_uid="11623:dx:3",
                    achievement=100.55,
                    official_rating=308,
                    is_b15=True,
                    in_b50=True,
                )
            ],
            last_rating=14620,
        )
        bests = store.get_peer_bests()
        assert "df:bob" in bests
        assert bests["df:bob"][0].chart_uid == "11623:dx:3"
        assert store.list_peers()[0].last_rating == 14620

        # ON DELETE CASCADE cleans up peer_bests when peer is removed.
        assert store.remove_peer("df:bob") is True
        assert store.get_peer_bests() == {}
        assert store.remove_peer("df:bob") is False

        # UserPrefs
        default_prefs = store.get_user_prefs("diving_fish:alice")
        assert default_prefs.blocked_charts == []
        prefs = UserPrefs(
            account_key="diving_fish:alice",
            blocked_charts=["834:sd:3"],
            blocked_tags=["纵连"],
            custom_params={"min_cnt": 500},
        )
        store.save_user_prefs(prefs)
        loaded_prefs = store.get_user_prefs("diving_fish:alice")
        assert loaded_prefs == prefs

        # Playlists
        pl = Playlist(
            id="pl-001",
            account_key="diving_fish:alice",
            name="周末冲 15000",
            chart_uids=["11623:dx:3"],
            status={"11623:dx:3": "pending"},
        )
        store.save_playlist(pl)
        got = store.get_playlist("pl-001")
        assert got is not None
        assert got.name == "周末冲 15000"
        assert [p.id for p in store.list_playlists("diving_fish:alice")] == ["pl-001"]
        assert store.delete_playlist("pl-001") is True
        assert store.get_playlist("pl-001") is None


def test_settings_defaults_and_empty_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_DIR", "")
    monkeypatch.setenv("DIVING_FISH_USERNAME", "   ")
    settings = Settings(_env_file=None)
    assert settings.default_provider == "diving_fish"
    assert settings.diving_fish_username is None
    assert settings.mcp_transport == "stdio"
    assert settings.mcp_port == 8765
    assert settings.default_account_key == "default"

    custom = Settings(
        _env_file=None,
        DATA_DIR=str(tmp_path / "data"),
        DIVING_FISH_USERNAME="tester",
    )
    assert custom.db_path == tmp_path / "data" / "maimai_recommender.db"
    assert custom.peer_snapshots_dir == tmp_path / "data" / "peer_snapshots"
    assert custom.default_account_key == "diving_fish:tester"


def test_adapter_registry() -> None:
    class DummyCatalog(CatalogAdapter):
        name = "dummy"

        async def fetch_catalog(self, *, etag: str | None = None):
            return ([], etag)

    class DummyStats(StatsAdapter):
        name = "dummy"

        async def fetch_stats(self, *, etag: str | None = None):
            return ([ChartStatsPayload(source="dummy", source_song_id="1", level_index=3)], etag)

    class DummyTag(TagAdapter):
        name = "dummy"

        async def fetch_tags(self, *, etag: str | None = None):
            return ([ChartTagsPayload(source="dummy", title="Song")], etag)

    class DummyScore(ScoreAdapter):
        name = "dummy"

        async def fetch_player_snapshot(
            self,
            account: str | None = None,
            *,
            charts_by_source_id: dict[str, list[CanonicalChart]] | None = None,
            **kwargs: Any,
        ) -> PlayerSnapshot:
            return PlayerSnapshot(account_key=account or "default", source="dummy")

    registry = AdapterRegistry()
    registry.register_catalog(DummyCatalog())
    registry.register_stats(DummyStats())
    registry.register_tag(DummyTag())
    registry.register_score(DummyScore())

    assert registry.list_catalogs() == ["dummy"]
    assert registry.list_stats() == ["dummy"]
    assert registry.list_tags() == ["dummy"]
    assert registry.list_scores() == ["dummy"]
    assert registry.get_catalog("dummy").name == "dummy"
    assert registry.get_stats("dummy").name == "dummy"
    assert registry.get_tag("dummy").name == "dummy"
    assert registry.get_score("dummy").name == "dummy"

    with pytest.raises(KeyError):
        registry.get_catalog("missing")
    with pytest.raises(KeyError):
        registry.get_stats("missing")
    with pytest.raises(KeyError):
        registry.get_tag("missing")
    with pytest.raises(KeyError):
        registry.get_score("missing")


def test_legacy_db_migration_dist_utage_removed_tags_and_source_ids(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "legacy.db"
    # Create an old schema DB WITHOUT dist_json, is_utage, is_removed.
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE charts (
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
            tags_json TEXT NOT NULL DEFAULT '[]',
            source_ids_json TEXT NOT NULL DEFAULT '{}',
            artist TEXT,
            genre TEXT,
            version TEXT,
            charter TEXT,
            level_label TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO charts (chart_uid, title, chart_type, level_index, ds, cnt, tags_json) "
        "VALUES ('old:sd:3', 'OldSong', 'sd', 3, 13.0, 100, '[\"耐力\"]')"
    )
    conn.commit()
    conn.close()

    dist_14 = [0, 0, 0, 0, 0, 0, 0, 0, 40, 25, 15, 10, 8, 2]
    with SQLiteStore(db_path) as store:
        # Old row survived migration with safe defaults.
        old = store.get_chart("old:sd:3")
        assert old is not None and old.dist is None and old.is_utage is False and old.is_removed is False

        active_chart = CanonicalChart(
            chart_uid="active:dx:3",
            title="ActiveDX",
            chart_type="dx",
            level_index=3,
            ds=14.6,
            is_new=True,
            cnt=500,
            dist=dist_14,
            tags=["星星谱", "交互"],
            source_ids={"diving_fish": "999", "custom_src": "custom_777"},
        )
        utage_chart = CanonicalChart(
            chart_uid="utage:dx:3",
            title="UtageSong",
            chart_type="dx",
            level_index=3,
            ds=0.0,
            is_utage=True,
            cnt=500,
            tags=["宴谱标签"],
        )
        assert store.upsert_charts([active_chart, utage_chart]) == 2

        loaded = store.get_chart("active:dx:3")
        assert loaded is not None and loaded.dist == dist_14

        # Default get_charts excludes utage & removed charts.
        assert {c.chart_uid for c in store.get_charts()} == {"old:sd:3", "active:dx:3"}
        assert {c.chart_uid for c in store.get_charts(include_utage=True)} == {
            "old:sd:3",
            "active:dx:3",
            "utage:dx:3",
        }

        # search_charts matches arbitrary keys inside source_ids_json.
        assert [c.chart_uid for c in store.search_charts("custom_777")] == ["active:dx:3"]

        # list_available_tags ignores utage charts and returns sorted distinct tags.
        assert store.list_available_tags() == ["交互", "星星谱", "耐力"]

        # Empty active list must be a safe no-op.
        assert store.mark_missing_charts_removed([]) == 0
        assert len(store.get_charts()) == 2

        # Soft-deleting missing charts hides old:sd:3 from default get_charts/search_charts/tags.
        assert store.mark_missing_charts_removed(["active:dx:3", "utage:dx:3"]) == 1
        assert [c.chart_uid for c in store.get_charts()] == ["active:dx:3"]
        assert store.search_charts("OldSong") == []
        assert len(store.search_charts("OldSong", include_removed=True)) == 1
        assert store.list_available_tags() == ["交互", "星星谱"]

        # Re-upserting active chart restores is_removed=0.
        store.upsert_charts([old])
        assert {c.chart_uid for c in store.get_charts()} == {"old:sd:3", "active:dx:3"}


def test_db_busy_timeout_permissions_like_escape_and_master_priority(tmp_path: Path) -> None:
    import os
    import stat

    db_path = tmp_path / "secure.db"
    with SQLiteStore(db_path) as store:
        # R-15: busy_timeout == 5000
        busy_timeout = store._conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert int(busy_timeout) == 5000

        # R-14: POSIX DB file mode strictly 0o600
        if os.name == "posix":
            assert stat.S_IMODE(db_path.stat().st_mode) == 0o600

        # R-17: literal % and _ matching + MASTER (3) preferred over Re:MASTER (4)
        charts = [
            CanonicalChart(
                chart_uid="pct:dx:3",
                title="100% Pure Love",
                chart_type="dx",
                level_index=3,
                ds=12.0,
            ),
            CanonicalChart(
                chart_uid="nopct:dx:3",
                title="1000 Pure Love",
                chart_type="dx",
                level_index=3,
                ds=12.0,
            ),
            CanonicalChart(
                chart_uid="under:dx:3",
                title="A_B Track",
                chart_type="dx",
                level_index=3,
                ds=12.0,
            ),
            CanonicalChart(
                chart_uid="nounder:dx:3",
                title="AXB Track",
                chart_type="dx",
                level_index=3,
                ds=12.0,
            ),
            CanonicalChart(
                chart_uid="remas_song:dx:4",
                title="DualDiffSong",
                chart_type="dx",
                level_index=4,
                ds=14.2,
            ),
            CanonicalChart(
                chart_uid="mas_song:dx:3",
                title="DualDiffSong",
                chart_type="dx",
                level_index=3,
                ds=13.7,
            ),
            CanonicalChart(
                chart_uid="exp_song:dx:2",
                title="DualDiffSong",
                chart_type="dx",
                level_index=2,
                ds=11.5,
            ),
        ]
        store.upsert_charts(charts)

        assert [c.chart_uid for c in store.search_charts("100%")] == ["pct:dx:3"]
        assert [c.chart_uid for c in store.search_charts("A_B")] == ["under:dx:3"]
        assert [c.chart_uid for c in store.search_charts("DualDiffSong")] == [
            "mas_song:dx:3",
            "remas_song:dx:4",
            "exp_song:dx:2",
        ]
