<div align="center">

# 🎯 maimai-recommender-mcp

**Personal maimai DX Rating-Push Coach · MCP Extension**

*舞萌 DX（maimai DX）私人上分教练 · AI 推分扩展插件*

<p>
  <a href="README.md">简体中文</a>
  &nbsp;·&nbsp;
  <a href="README_EN.md"><strong>English</strong></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-2.0%2B-6366F1?style=flat-square&logoColor=white" alt="MCP 2.0+" />
  <img src="https://img.shields.io/badge/Data-DivingFish%20%7C%20LXNS%20%7C%20DXRating-0EA5E9?style=flat-square" alt="Data Sources" />
  <a href="https://github.com/superguyDiluc/maimai-recommender-mcp/actions/workflows/ci.yml"><img src="https://github.com/superguyDiluc/maimai-recommender-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square" alt="License: MIT" />
</p>

</div>

---

<a id="overview"></a>
## ✨ Overview / 双语简介

- **English**: A personal **maimai DX** rating-push plugin for **Muse** or any MCP-compatible AI assistant. Pair it with a base lookup plugin (such as [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)) for B50 images and score lookup, while this extension answers the practical arcade question: ***"Given my current skill and playstyle, what songs should I play next to gain Rating fastest?"***
- **中文**：给 **Muse** 或任意 MCP 兼容 AI 装上的舞萌 DX 上分教练插件，负责画出你的 7 维能力雷达图、一键抄同分段 B50 作业，并按定数分档推荐最贴合你手感的吃分歌单。

> [!TIP]
> **Accurate In-Game Math, Personalized Song Picking**
> - **Rating gains** are always calculated strictly from **official chart constants**, matching in-game `SS+ / SSS / SSS+` gains down to the exact point.
> - **Song rankings** combine real community difficulty with your personal strengths and weaknesses — boosting charts that fit your hands and avoiding ones that trip you up, without ever distorting real Rating math.

---

## 📑 Table of Contents

- [✨ Overview / 双语简介](#overview)
- [🚀 Key Features](#features)
- [💬 Example Output](#preview)
- [🛠️ What Your AI Can Do (8 Tools)](#tools)
- [📦 Quick Start (Install & Configure)](#setup)
- [🔗 Connect to Muse](#muse)
- [🧩 Advanced & Developer Notes](#advanced)
- [📄 Credits, License & Disclaimer](#license-disclaimer)

---

<a id="features"></a>
## 🚀 Key Features

| Feature | How It Helps You |
| :--- | :--- |
| **🎨 `circle`-Theme Posters + `structuredContent`** | All 4 core analytics tools render crisp maimai DX `circle`-theme posters via **SVG + `resvg-py`** (Rust engine, ~0.3–1.2s) with **4-source jacket fallback + 12h SQLite negative cache**, automatic **Noto Sans CJK SC** download (SIL OFL 1.1) when system CJK fonts are absent, and PNG→WebP auto-switching over 1.2MB. Supports `output_format="both" \| "image" \| "text"` (default `"both"`) plus standard MCP **`structuredContent`**. |
| **🕸️ 7-Axis Personal Talent Radar** | Uses dynamic catalog-calibrated conditional percentiles across **7 axes** — **Tap / Slide / Hold & Touch / Break Density / Notes Stamina / Fast BPM / Slow & Mid BPM** — with `w_level` weighting and B50-only positive-affinity traction. B50-only disclaimers are **pinned to the top**, and `"image"` mode returns a concise summary without repeating the 7-row markdown table. |
| **📊 Tiered Push Lists & Floor Priority** | Groups recommendations by every **`0.1` constant tier** with smooth step-ladder milestones and adaptive 14-bucket `dist` recall. `pool="auto"` prioritizes whichever pool has the **lower floor**, and reports remaining **B35/B15 empty slots** plus slot-fill gains without downgrading anchors. |
| **👥 One-Click Peer B50 Staples** | Generates dual-section 5-column B35 & B15 homework posters for your target Rating bracket with clear **In B50 / Ready to Patch / Unplayed** card states, backed by L2 friends, L3 snapshots, or zero-config L1 global fallback. |
| **🔌 Smart Split Routing, System CA & QR Sync** | Syncs from **Diving-Fish**, **LXNS** (`developer` / `personal`), or **CN arcade QR** (`--extra qr` now bundles `opencv-python-headless` + `ARCADE_PROXY`). Features **symmetric domestic fallback** (retrying via proxy once on connect/timeout/`SSL: WRONG_VERSION_NUMBER`) and merges OS trust store + `SSL_CERT_FILE` + `CUSTOM_CA_BUNDLE` + `certifi`. |

---

<a id="preview"></a>
## 💬 Example Output

Ask your AI **"I'm at 14300, recommend songs to push toward 15000"**:

```text
B35 Floor: 287 | B15 Floor: 285 | Stage Target: 15000 | Range: 13.1 ~ 13.8

[13.8 Tier] 🟠 Gentle Stretch
1. OMAKENO Stroke [MAS DX / B35] — Unplayed | Official 13.8 / Global 13.32 / For You 12.72 | Global SSS+ 56%
   🎯 Net Gain: SS+ +2 | SSS +11 | SSS+ +23

[13.7 Tier] 🟠 Gentle Stretch
1. CiRCLE CAMPAiGN [MAS DX / B15] — Unplayed | Official 13.7 / Global 13.27 / For You 12.68 | Global SSS+ 60%
   🎯 Net Gain: SS+ +2 | SSS +10 | SSS+ +23

[13.3 Tier] 🔵 Core Push
1. ローリンガール [MAS DX / B15] — Current 100.00% (Quick Patch) | Official 13.3 / Global 12.86 / For You 12.22
   🎯 Net Gain: SSS+ +12 (only 0.50% away)
```

---

<a id="tools"></a>
## 🛠️ What Your AI Can Do (8 Tools)

Just chat naturally — your AI picks the right tool automatically:

| Try Asking… | Tool | What It Does |
| :--- | :--- | :--- |
| *"Show my maimai talent radar chart"* | `get_player_talent_tree` | Renders the `1440×920` `circle`-theme talent poster (7-axis radar + tag bars + Top 3 representative jackets), top-pinned B50-only notice, and `structuredContent`. |
| *"Recommend songs to reach 15000"*<br>*"Show only 13.7–13.8 B15 charts"* | `recommend_by_ds_tiers` | Builds per-`0.1` tiered push lists, 5-column real-jacket poster (`max_tiers`, default 5), milestone bar, and `structuredContent`. |
| *"What B50 songs do 14500 players play?"* | `get_peer_b50_reference` | Generates dual-section B35/B15 homework posters and `structuredContent` with distinct In B50 / Patchable / Unplayed visual states. |
| *"Is song XXX good for me to push?"* | `explain_chart_fit` | Renders the `1120×480` shareable single-chart checkup card (3-point DS/Fit/Personal scale + gain math + verdict) and `structuredContent`. |
| *"Sync my latest Diving-Fish / LXNS scores"*<br>*"Update my scores with this CN QR"* | `sync_player_data` | Pulls and saves your latest scores and song catalog locally. |
| *"Add friend xxx as a peer / refresh peers"* | `manage_peer_group` | Lists, adds, removes, and refreshes public B50 accounts used for L2 peer references. |
| *"Block this song / exclude stamina charts"* | `manage_blacklist` | Lists, blocks, or unblocks charts and canonical DXRating tags from future recommendations. |
| *"Save tonight's push list / mark it done"* | `manage_playlists` | Lists, saves, updates completion status, or deletes your arcade push playlists. |

---

<a id="setup"></a>
## 📦 Quick Start (Install & Configure)

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/).

### Step 1: Clone & Install

```bash
git clone https://github.com/superguyDiluc/maimai-recommender-mcp.git
cd maimai-recommender-mcp
uv sync
```

<details>
<summary><strong>Optional: Enable CN Arcade Login QR Sync (<code>maimai-py</code>)</strong></summary>

```bash
uv sync --extra qr
```

> Bundles both `maimai-py` and `opencv-python-headless` (precompiled wheel, no system `libzbar0` needed) for QR strings and image decoding. Set `ARCADE_PROXY` if cloud egress IPs are blocked by the CN title server.

</details>

### Step 2: Add Your Prober Account (`.env`)

Copy `.env.example` to `.env` and fill in your preferred score tracker:

| Variable | Recommended | Default | Purpose |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | Optional | `diving_fish` | `diving_fish`, `lxns`, or `arcade_qr` |
| `DIVING_FISH_USERNAME` | Yes | — | Your Diving-Fish username (case-insensitive; public B50) |
| `DIVING_FISH_IMPORT_TOKEN` | Yes | — | Diving-Fish Import Token (works standalone; unlocks full history & sharper profiling) |
| `LXNS_FRIEND_CODE` | Optional | — | Your LXNS friend code (required for `developer` token mode) |
| `LXNS_API_TOKEN` | Optional | — | Your LXNS API token |
| `LXNS_TOKEN_TYPE` | Optional | `developer` | `developer` (`Authorization` + `/maimai/player/{fc}/...`) or `personal` (`X-User-Token` + `/user/maimai/player/...`) |
| `ENABLE_LXNS_ALIASES` | Optional | `true` | Merge public LXNS CN song nicknames (no token required) |
| `DEFAULT_OUTPUT_FORMAT` | Optional | `both` | Default output channel for the 4 core tools: `both` (poster + markdown), `image` (poster + concise summary), or `text` |
| `IMAGE_FORMAT` | Optional | `auto` | Poster image format: `auto` (lossless PNG ≤ 1.2MB, WebP q=90 above) \| `png` \| `webp` |
| `OUTPUT_DIR` | Optional | *`DATA_DIR/renders`* | Output directory when `save_to_file=true` (`0600` perms on POSIX) |
| `AUTO_DOWNLOAD_FONTS` | Optional | `true` | Auto-download open-source **Noto Sans CJK SC** (SIL OFL 1.1) into `${DATA_DIR}/assets/fonts/` when no system CJK font is found |
| `CARD_FONT_DIR` | Optional | — | Optional directory of custom `.ttf`/`.otf`/`.ttc` fonts (higher priority than cache/system/download) |
| `COVER_BASE_URLS` | Optional | — | Optional comma-separated jacket mirror templates (`{base_id}`, `{df_id}`, `{df_id_5}`, `{base_id_5}`, `{image_name}`) |
| `NETWORK_MODE` | Optional | `auto` | Symmetric smart routing: `auto` (CN direct with 1x proxy fallback incl. SSL errors; overseas via proxy), `direct`, or `proxy_all` |
| `OVERSEAS_PROXY` | Optional | *Auto-detect* | HTTP/SOCKS5 proxy for overseas DXRating and domestic fallback (e.g. `socks5://127.0.0.1:7897`) |
| `ARCADE_PROXY` | Optional | *Fallback* | Dedicated residential/arcade proxy for CN QR sync when cloud IPs are blocked |
| `CUSTOM_CA_BUNDLE` | Optional | — | Extra CA bundle file/dir (also merges OS trust store, `SSL_CERT_FILE`, `SSL_CERT_DIR`, and `certifi`) |
| `DIVING_FISH_BASE_URL` / `LXNS_BASE_URL` / `DXRATING_DATA_URL` | Optional | Official URLs | Optional mirror or reverse-proxy endpoint overrides |
| `RADAR_FONT_PATH` | Optional | *Auto-detect* | Custom CJK font file path (highest priority) |
| `QR_ALLOW_LOCAL_FILE` | Optional | *By transport* | Allow local file paths in `qr_payload` (`true` on `stdio`, `false` on `streamable-http` by default) |
| `QR_MAX_IMAGE_BYTES` | Optional | `5242880` | Max allowed QR image size in bytes (local file or decoded base64, default 5 MiB) |
| `MCP_TRANSPORT` | Optional | `stdio` | `stdio` (local) or `streamable-http` (remote) |
| `MCP_HOST` / `MCP_PORT` | Optional | `127.0.0.1` / `8765` | Host and port for HTTP mode |
| `MCP_AUTH_TOKEN` | Optional | — | Optional Bearer token for HTTP mode (enforces `Authorization: Bearer <token>`; strongly recommended on non-loopback hosts) |
| `DATA_DIR` | Optional | `~/.local/share/maimai-recommender-mcp` | Local folder for saved scores, playlists, and cache (`0600` SQLite perms on POSIX) |

---

<a id="muse"></a>
## 🔗 Connect to Muse

Works best alongside [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp).

### Option A: Local `stdio` (Recommended)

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

### Option B: Standalone HTTP Server (For Remote Muse)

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

> **Security Tip**: On loopback (`127.0.0.1`), HTTP mode stays zero-config with no auth required. If you bind to `0.0.0.0` or expose the server on a LAN/public network, set `MCP_AUTH_TOKEN` and pass `Authorization: Bearer <your-token>` from your MCP client.

> **First-Time Tip**: Once connected, simply tell your AI **"Sync my maimai data"** — after the initial sync finishes in a few seconds, you're ready to generate radar charts, peer lists, and push plans anytime!

---

<a id="advanced"></a>
## 🧩 Advanced & Developer Notes

<details>
<summary><strong>Expand: System Architecture, Custom Peer Snapshots & Running Tests</strong></summary>

### Architecture

```mermaid
flowchart LR
    Agent["Muse / MCP Client"] --> Base["Base MCP\nLookup / B50 Card / Plates"]
    Agent --> Ext["maimai-recommender-mcp\nTalent Radar / Peer B50 / Tiered Push"]

    subgraph Sources["External Data Sources"]
        S1["Diving-Fish\nCatalog / Fit Diff / Stats / Scores"]
        S2["DXRating\nCommunity Style Tags / Aliases"]
        S3["LXNS\nCatalog / B50 / Scores"]
        S4["CN Arcade QR\nLogin Code Sync"]
    end

    subgraph Core["Local Store & Engines"]
        DB[("Local SQLite\nMerged Charts / Offline Scores\nPeers / Blacklist / Playlists")]
        E1["Talent Tree Engine\n7-Axis Profile + Personal Difficulty"]
        E2["Peer Reference Engine\nFriends + Snapshots + Global Fallback"]
        E3["Tiered Recommender\nAuto Step-Ladder + Per-0.1 Ranking"]
        Viz["Radar Renderer\nPNG / SVG"]
    end

    S1 & S2 & S3 & S4 --> DB
    DB <--> E1 & E2 & E3
    E1 --> E3
    E1 --> Viz
    E2 --> E3
    Ext <--> Core
```

### Custom Peer Bracket Snapshots (Optional)

Drop JSON files into `${DATA_DIR}/peer_snapshots/{low}_{high}.json` (e.g., `14000_14500.json`) to supply custom bracket frequencies:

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

### Development & Tests

```bash
uv sync --dev
uv run pytest -v
```

</details>

---

<a id="license-disclaimer"></a>
## 📄 Credits, License & Disclaimer

### Data Sources & Acknowledgements

- **Data from [DXRating](https://dxrating.net)** ([`gekichumai/dxrating`](https://github.com/gekichumai/dxrating)): community chart style tags and song aliases.
- **[Diving-Fish Prober](https://www.diving-fish.com/maimaidx/prober/)**: song catalog constants, fitted difficulties (`fit_diff`), global score distributions, and score sync APIs.
- **[LXNS Prober](https://maimai.lxns.net/)**: CN score lookup and sync APIs.
- **[`TrueRou/maimai.py`](https://github.com/TrueRou/maimai.py)** (Apache-2.0): optional dependency (`--extra qr`) for CN arcade QR score sync.

### Copyright & Unofficial Notice

- All **maimai DX** song titles, chart metadata, game assets, and trademarks belong to **SEGA** and their respective rights holders.
- This project is an unofficial fan-made utility and is not affiliated with SEGA or Wahlap Technology.

### Usage Compliance & Privacy Notice

- **Open-source license vs. platform Terms of Service**: While the optional CN arcade QR sync (`--extra qr`) is fully compliant under open-source licenses, it interacts with non-public arcade endpoints. It is strictly intended for **personal use to sync your own scores only** — do not use it for bulk scraping or public proxy services.
- Keep your personal tokens in `.env` and any locally cached credentials in SQLite private and secure.

### License

This project's source code is licensed under the **[MIT License](LICENSE)**.
