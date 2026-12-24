# `maimai-recommender-mcp`

Extension-layer MCP server for **maimai DX** designed to run alongside a base score-lookup MCP (such as [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)) inside Muse or any MCP-compatible AI agent.

- **Base MCP (`maimai-mcp`)**: score queries, B50 image rendering, song/alias lookup, plate progress.
- **Extension MCP (`maimai-recommender-mcp`)**: *what should I play next to gain Rating fastest and match my strengths?*

> **Strict difficulty isolation:** Official `ds` is used **exclusively** for real Rating arithmetic. `fit_diff` and `personal_diff` are used **exclusively** for ranking, tier recommendations, and explanations.

---

## Architecture

- **Adapters (`adapters/`)** normalize every source into the internal Canonical Schema (`CanonicalChart` / `CanonicalScore`):
  - `DivingFishAdapter` — `/music_data`, `/chart_stats`, public B50 (`/query/player`), and full records (`/player/records`) with `ETag` caching.
  - `DXRatingAdapter` — `miruku.dxrating.net/api/v1/dxdata` community chart style tags (`zh-Hans`) and aliases.
  - `LxnsAdapter` — optional LXNS catalog, B50, and full scores.
  - `ArcadeQrAdapter` — CN arcade `SGWCMAID` login QR sync (requires optional `qr` extra).
- **Storage (`data/store.py`)** — zero-ops SQLite persistence (WAL mode) storing merged catalog, latest synced player snapshot (offline-ready), L2 peer groups, blacklists, and arcade push playlists.
- **Engines (`engine/`)**:
  - `TalentTreeEngine` — 6 universal Layer-1 axes (`tap`, `slide`, `hold_touch`, `break`, `notes`, `bpm`) + Layer-2 DXRating tag biases + `personal_diff`.
  - `PeerB50Engine` — L2 peer groups + L3 static snapshots, with zero-config L1 global popular fallback.
  - `TierRecommenderEngine` — humanized `auto` step-ladder bounds (or `custom` `ds` bounds) + independent per-`0.1`-`ds` two-stage recall & `personal_diff` reranking.
- **Visualization (`viz/radar.py`)** — 2× supersampled dark-card PNG radar chart via Pillow (with automatic pure-Python SVG fallback).
- **MCP Server (`server.py`)** — built on `mcp.server.mcpserver.MCPServer` (`mcp>=2.0`, which replaced v1 `FastMCP`), exposing 6 high-cohesion tools over `stdio` or `streamable-http`.

### Registered MCP Tools (6)

1. `get_player_talent_tree(account?, render_chart=True)` — 6-axis talent tree, B35/B15 floor diagnostics, `personal_diff` offsets, and attached PNG/SVG radar `ImageContent`.
2. `get_peer_b50_reference(target_rating_bucket?, pool="all", top_n=20, account?)` — high-frequency B35/B15 reference list for a 500-Rating bucket annotated against your latest snapshot.
3. `recommend_by_ds_tiers(strategy="auto", target_rating?, aggression="balanced", ds_min?, ds_max?, pool="auto", focus="all", per_tier_limit=5, recall_size=15, min_gain=1, include_tags?, exclude_tags?, account?)` — per-`0.1`-`ds` two-stage recall & rerank push list.
4. `explain_chart_fit(song_query, difficulty?, account?)` — single-chart `ds` / `fit_diff` / `personal_diff` / `personal_dividend` report and exact official `SS+/SSS/SSS+` gains.
5. `sync_player_data(provider?, account?, qr_payload?, force_refresh_catalog=False)` — syncs latest scores offline (Diving-Fish / LXNS / CN `SGWCMAID` QR) and refreshes catalog cache if stale or forced.
6. `manage_user_prefs(action, payload?, account?)` — manages L2 peers (`add_peer`, `remove_peer`, `refresh_peers`), blacklists (`block_chart`, `unblock_chart`, `block_tag`, `unblock_tag`), and playlists (`save_playlist`, `update_playlist_status`, `delete_playlist`, `list`).

---

## Installation

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

```bash
cd maimai-recommender-mcp
uv sync
```

### Optional CN Arcade QR Support (`maimai-py`)

```bash
uv sync --extra qr
```

> `httpx` is pinned to `>=0.28.0,<0.29.0` for compatibility with `maimai-py==1.7.0`. For QR **image** decoding (instead of passing a raw `SGWCMAID...` string), also install `opencv-python-headless` or `pyzbar`.

---

## Configuration (`.env`)

Copy `.env.example` to `.env` and fill in your credentials:

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | No | `diving_fish` | `diving_fish` or `lxns` |
| `DIVING_FISH_USERNAME` | Recommended | — | Diving-Fish username (public B50) |
| `DIVING_FISH_IMPORT_TOKEN` | Recommended | — | Diving-Fish Import Token (full records for `patch` & accurate profile) |
| `LXNS_FRIEND_CODE` | No | — | LXNS friend code |
| `LXNS_API_TOKEN` | No | — | LXNS developer/personal API token |
| `MCP_TRANSPORT` | No | `stdio` | `stdio` or `streamable-http` |
| `MCP_HOST` | No | `127.0.0.1` | Bind host for `streamable-http` |
| `MCP_PORT` | No | `8765` | Bind port for `streamable-http` |
| `DATA_DIR` | No | `~/.local/share/maimai-recommender-mcp` | SQLite DB & L3 snapshots directory |

---

## Muse Integration

Mount alongside `antinomie1/maimai-mcp` in Muse's MCP configuration.

### Option A: `stdio` (default, recommended locally)

```json
{
  "mcpServers": {
    "maimai-recommender": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/maimai-recommender-mcp",
        "run",
        "maimai-recommender-mcp"
      ],
      "env": {
        "DEFAULT_PROVIDER": "diving_fish",
        "DIVING_FISH_USERNAME": "your_username",
        "DIVING_FISH_IMPORT_TOKEN": "your_import_token"
      }
    }
  }
}
```

### Option B: `streamable-http`

Start the server:

```bash
MCP_TRANSPORT=streamable-http MCP_HOST=127.0.0.1 MCP_PORT=8765 uv run maimai-recommender-mcp
```

Then configure Muse:

```json
{
  "mcpServers": {
    "maimai-recommender": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

### Suggested Workflow

1. Call `sync_player_data` once (and whenever you finish an arcade session).
2. Ask Muse for your radar chart (`get_player_talent_tree`), a push plan to your target rating (`recommend_by_ds_tiers`), peer staples (`get_peer_b50_reference`), or a single-chart check (`explain_chart_fit`).
3. Add friends' public accounts via `manage_user_prefs(action="add_peer", ...)` and run `refresh_peers` to power L2 peer aggregation.

---

## L3 Static Peer Snapshots (`peer_snapshots/`)

Place bucket JSON files at `${DATA_DIR}/peer_snapshots/{low}_{high}.json` (e.g. `14000_14500.json`). `PeerB50Engine` automatically detects and fuses them with any L2 peers in SQLite:

```json
{
  "bucket": "14000-14500",
  "sample_size": 120,
  "updated_at": "2026-12-25",
  "b15_freq": [
    { "chart_uid": "10103:dx:3", "freq": 0.64, "median_acc": 100.52 }
  ],
  "b35_freq": [
    { "chart_uid": "100:sd:3", "freq": 0.58, "median_acc": 100.61 }
  ]
}
```

---

## Development & Tests

```bash
uv sync --dev
uv run pytest -v
```
