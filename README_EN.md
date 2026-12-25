<div align="center">

# 🎯 maimai-recommender-mcp

**Personalized Push-Song Recommendation & Analytics Extension MCP Server for maimai DX**

*面向舞萌 DX（maimai DX）的个性化上分推荐与能力分析扩展层 MCP Server。*

<p>
  <a href="README.md">简体中文</a>
  &nbsp;·&nbsp;
  <a href="README_EN.md"><strong>English</strong></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-2.0%2B-6366F1?style=flat-square" alt="MCP 2.0+" />
  <img src="https://img.shields.io/badge/Transport-stdio%20%7C%20Streamable%20HTTP-0EA5E9?style=flat-square" alt="Transport" />
  <img src="https://img.shields.io/badge/Storage-SQLite%20(WAL)-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite" />
  <img src="https://img.shields.io/badge/Tests-127%20passed-22C55E?style=flat-square" alt="Tests" />
</p>

</div>

---

## ✨ Overview / 双语简介

- **English**: `maimai-recommender-mcp` is an extension-layer MCP server crafted for **Muse** and any MCP-compatible AI agent. Designed to run alongside a base lookup MCP (such as [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)), it answers the question every player asks at the arcade: ***"Given my current B50 and personal playstyle, what charts should I play next to gain Rating fastest?"***
- **中文**：推荐与基础查分 MCP（如 `antinomie1/maimai-mcp`）并行挂载至 Muse。基础层负责查分与 B50 出图，本扩展层专注提供 **六维个人天赋树雷达图**、**同分段高频 B50 参考** 与 **每 `0.1` 定数独立分档个性化推分**。

> [!IMPORTANT]
> **Strict Difficulty Isolation (First Principle)**
> - **Official constant `ds`** is used **exclusively** for real Rating and net-gain arithmetic (`Decimal` floor, matching in-game math 1:1).
> - **Personal perceived difficulty `personal_diff`** adjusts Diving-Fish `fit_diff` using your strengths/weaknesses (lower for strengths, higher for weaknesses) and is used **exclusively** for ranking and chart-fit explanations — never polluting official Rating calculations.

---

## 🚀 Key Highlights

| Module | What It Delivers |
| :--- | :--- |
| **🕸️ 6-Axis Talent Tree & Radar Chart** | Computes 6 universal Layer-1 axes from 100%-coverage chart attributes (`tap`, `slide`, `hold_touch`, `break`, `notes`, `bpm`) + Layer-2 DXRating community style tags, and renders a **2× supersampled dark-card PNG radar chart** (pure-Python SVG fallback included). |
| **📊 Independent per-`0.1`-`ds` Tier Recommender** | Zero black-box weights and zero low-`ds` crowding. Each `0.1` tier independently runs **Net-Gain Filter → Global High-Rank (SSS/SSS+) Recall → `personal_diff` Rerank**. Supports humanized **`auto` step-ladder bounds** (e.g., `10000 → 15000` decomposes into realistic milestones with controlled small-stretch) and **`custom` ranges**. |
| **👥 One-Click Peer B50 Reference** | Aggregates **L2 public peer accounts** and **L3 static 500-Rating bucket snapshots** (with mathematically clamped L1 global fallback when unconfigured) into B35/B15 staple lists annotated with your completion status and potential Rating gain. |
| **🔌 Canonical Schema & Multi-Source Adapters** | Unified `CanonicalChart` / `CanonicalScore` models decouple core engines from external APIs. Ships with **Diving-Fish, DXRating, LXNS, and CN `SGWCMAID` Arcade QR** adapters, plus offline SQLite persistence for latest scores, blacklists, peer groups, and arcade playlists. |

---

## 🧩 Architecture

```mermaid
flowchart LR
    Agent["Muse / MCP Client"] --> Base["Base MCP: maimai-mcp\nLookup / B50 Card / Plates"]
    Agent --> Ext["Extension MCP: maimai-recommender-mcp\nTalent Radar / Peer B50 / Tiered Push"]

    subgraph Adapters["Channel Adapters (Canonical Schema)"]
        A1["DivingFishAdapter\nCatalog / fit_diff / Stats / Scores"]
        A2["DXRatingAdapter\n21 Community Tags / Aliases"]
        A3["LxnsAdapter\nLXNS Catalog / B50 / Scores"]
        A4["ArcadeQrAdapter\nCN SGWCMAID QR Sync"]
    end

    subgraph Core["Local Store & Core Engines"]
        DB[("SQLite (WAL)\nMerged Charts / Offline Scores\nPeers / Blacklist / Playlists")]
        E1["TalentTreeEngine\n6-Axis Radar + personal_diff"]
        E2["PeerB50Engine\nL1 / L2 / L3 Peer Aggregation"]
        E3["TierRecommenderEngine\nStep-Ladder + 0.1-ds Recall/Rerank"]
        Viz["viz/radar.py\n2x PNG / SVG Renderer"]
    end

    A1 & A2 & A3 & A4 --> DB
    DB <--> E1 & E2 & E3
    E1 --> E3
    E1 --> Viz
    E2 --> E3
    Ext <--> Core
```

---

## 🛠️ Registered MCP Tools (6)

| Feature Area | Tool Name | Purpose |
| :--- | :--- | :--- |
| **Talent Radar** | `get_player_talent_tree` | 6-axis ability scores, DXRating tag offsets, B35/B15 floor diagnostics, and attached PNG/SVG radar `ImageContent`. |
| **Peer B50 Staples** | `get_peer_b50_reference` | High-frequency B35/B15 reference list for a 500-Rating bucket annotated against your latest persisted snapshot. |
| **Tiered Push List** | `recommend_by_ds_tiers` | Per-`0.1`-`ds` two-stage recall & rerank recommender (`auto` step-ladder or `custom` `ds_min`..`ds_max`; `all` / `patch` / `anti_weakness` focus). |
| **Single-Chart Audit** | `explain_chart_fit` | Deep breakdown of `ds`, `fit_diff`, `personal_diff`, personal dividend, matched tags, and exact official `SS+/SSS/SSS+` net gains. |
| **Score & Catalog Sync** | `sync_player_data` | Updates & persists latest scores offline (Diving-Fish / LXNS / CN `SGWCMAID` QR) and refreshes catalog cache on demand. |
| **Preferences & Memory** | `manage_user_prefs` | Manages L2 public peers (`add_peer` / `refresh_peers`), chart/tag blacklists, and arcade playlists. |

---

## 📦 Installation & Configuration

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/superguyDiluc/maimai-recommender-mcp.git
cd maimai-recommender-mcp
uv sync
```

<details>
<summary><strong>Optional: CN Arcade QR Login Sync (<code>maimai-py</code>)</strong></summary>

```bash
uv sync --extra qr
```

> `httpx` is pinned to `>=0.28.0,<0.29.0` for compatibility with `maimai-py==1.7.0`. Raw `SGWCMAID...` strings work out of the box; for QR **image** decoding, also install `opencv-python-headless` or `pyzbar`.

</details>

### Environment Variables (`.env`)

Copy `.env.example` to `.env`:

| Variable | Recommended | Default | Description |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | Optional | `diving_fish` | `diving_fish` or `lxns` |
| `DIVING_FISH_USERNAME` | Yes | — | Diving-Fish username (public B50) |
| `DIVING_FISH_IMPORT_TOKEN` | Yes | — | Diving-Fish Import Token (full records for `patch` & accurate profiling) |
| `LXNS_FRIEND_CODE` | Optional | — | LXNS friend code |
| `LXNS_API_TOKEN` | Optional | — | LXNS developer/personal API token |
| `MCP_TRANSPORT` | Optional | `stdio` | `stdio` or `streamable-http` |
| `MCP_HOST` / `MCP_PORT` | Optional | `127.0.0.1` / `8765` | Bind host & port for `streamable-http` |
| `DATA_DIR` | Optional | `~/.local/share/maimai-recommender-mcp` | SQLite DB & L3 snapshots directory |

---

## 🔗 Muse Integration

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

```bash
MCP_TRANSPORT=streamable-http MCP_HOST=127.0.0.1 MCP_PORT=8765 uv run maimai-recommender-mcp
```

```json
{
  "mcpServers": {
    "maimai-recommender": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

<details>
<summary><strong>L3 Static Peer Snapshots (<code>${DATA_DIR}/peer_snapshots/</code>)</strong></summary>

Drop bucket JSON files at `${DATA_DIR}/peer_snapshots/{low}_{high}.json` (e.g., `14000_14500.json`). `PeerB50Engine` automatically detects and fuses them with SQLite L2 peers:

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

</details>

---

## 🧪 Development & Tests

```bash
uv sync --dev
uv run pytest -v
```
