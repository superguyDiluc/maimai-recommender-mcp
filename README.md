<div align="center">

# 🎯 maimai-recommender-mcp

**面向舞萌 DX（maimai DX）的个性化上分推荐与能力分析扩展层 MCP Server**

*An extension-layer MCP server for **maimai DX** delivering 6-axis talent radar analysis, peer B50 staples, and zero-black-box per-0.1-ds push recommendations.*

<p>
  <a href="README.md"><strong>简体中文</strong></a>
  &nbsp;·&nbsp;
  <a href="README_EN.md">English</a>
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

## ✨ 双语简介 / Overview

- **中文**：`maimai-recommender-mcp` 专为 **Muse** 或任意 MCP 兼容 AI Agent 打造，推荐与基础查分 MCP（如 [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)）并行挂载。基础层负责查分、出图与牌子进度，本项目专注回答核心痛点——**“结合我现在的 B50 和手感偏好，下一把到底打什么歌最容易涨分？”**
- **English**: Designed to run alongside a base score-lookup MCP (such as [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)) inside Muse or any MCP-compatible agent. While the base server handles score lookups and B50 card rendering, this extension focuses on **personalized rating-push decisions** — profiling your strengths/weaknesses, benchmarking peer B50 staples, and generating transparent per-`0.1`-`ds` push lists.

> [!IMPORTANT]
> **核心第一性原则（双定数严格隔离）**
> - **官方定数 `ds`**：**唯一**用于真实单曲 Rating 与净涨分计算（`Decimal` 向下取整，与游戏内分毫不差）。
> - **个人体感定数 `personal_diff`**：在全网拟合定数 `fit_diff` 基础上叠加个人强弱项偏移（强项减分、弱项加分），**仅用于分档重排与选歌体检**，绝不污染真实算分。

---

## 🚀 核心功能

| 模块 | 核心亮点 |
| :--- | :--- |
| **🕸️ 个人天赋树 & 圆形雷达图** | 基于水鱼全谱 100% 共有属性计算 **6 维能力评分**（点击底力 / 星星滑键 / 长条触控 / 绝赞抗压 / 耐力物量 / 高低速 BPM）+ DXRating 社区标签细化，自动渲染 **2× 超采样高清 PNG 雷达图**（纯 Python SVG 自动兜底）。 |
| **📊 每 `0.1` 定数独立分档推荐** | 彻底告别低定数霸榜与黑盒权重。每 `0.1` 档独立执行 **「净涨分过滤 → 全网高评级率（SSS/SSS+）召回 → `personal_diff` 个人偏好重排」**，并支持 **`auto` 人性化阶梯模式**（如 `10000 → 15000` 自动拆解近期里程碑并允许受控小越级）与 **`custom` 自选区间模式**。 |
| **👥 一键同分段高频 B50 参考** | 独立功能。按每 `500 Rating` 分段聚合 **L2 公开标杆玩家库** 与 **L3 静态分段快照**（零配置时自动回退至经过下界校验的 L1 全网热曲），对照你的本地最新成绩标出「已入 B50 / 可补分 / 未游玩」。 |
| **🔌 统一内部标准 & 多渠道适配器** | 内部唯一 `CanonicalChart` / `CanonicalScore` 模型解耦所有平台，内置 **水鱼 / DXRating / 落雪 / 国服 `SGWCMAID` 二维码** 适配器；最新成绩离线持久化至 SQLite，支持黑名单与机厅待推歌单记忆。 |

---

## 🧩 架构总览

```mermaid
flowchart LR
    Agent["Muse / MCP Client"] --> Base["基础层: maimai-mcp\n查分 / B50 出图 / 牌子"]
    Agent --> Ext["扩展层: maimai-recommender-mcp\n天赋树 / 同分段参考 / 分档推分"]

    subgraph Adapters["渠道适配器层 (Canonical Schema)"]
        A1["DivingFishAdapter\n曲库 / 拟合定数 / 全网分布 / 成绩"]
        A2["DXRatingAdapter\n21 项中文谱面 Tags / 别名"]
        A3["LxnsAdapter\n落雪曲库 / B50 / 全量成绩"]
        A4["ArcadeQrAdapter\n国服 SGWCMAID 二维码导分"]
    end

    subgraph Core["本地存储与核心引擎"]
        DB[("SQLite (WAL)\n统一宽表 / 离线最新成绩\n标杆库 / 黑名单 / 歌单")]
        E1["TalentTreeEngine\n6 维雷达 + personal_diff"]
        E2["PeerB50Engine\nL1 / L2 / L3 同分段聚合"]
        E3["TierRecommenderEngine\n阶梯定界 + 每 0.1 档两阶段重排"]
        Viz["viz/radar.py\n2x PNG / SVG 雷达图"]
    end

    A1 & A2 & A3 & A4 --> DB
    DB <--> E1 & E2 & E3
    E1 --> E3
    E1 --> Viz
    E2 --> E3
    Ext <--> Core
```

---

## 💬 推荐输出效果示意

```text
当前 B35 地板：287 ｜ B15 地板：285 ｜ 阶段目标：15000 ｜ 推荐区间：13.1 ~ 13.8

【13.8 档】🟠 小越级冲刺档
1. OMAKENO Stroke [MAS DX / B35] — 未游玩 | ds 13.8 / 拟合 13.32 / 体感 12.72 | 全网 SSS+率 56%
   🎯 精确净涨分：SS+ +2 ｜ SSS +11 ｜ SSS+ +23

【13.7 档】🟠 小越级冲刺档
1. CiRCLE CAMPAiGN [MAS DX / B15] — 未游玩 | ds 13.7 / 拟合 13.27 / 体感 12.68 | 全网 SSS+率 60%
   🎯 精确净涨分：SS+ +2 ｜ SSS +10 ｜ SSS+ +23

【13.3 档】🔵 主力推分档
1. ローリンガール [MAS DX / B15] — 当前 100.00%（补分）| ds 13.3 / 拟合 12.86 / 体感 12.22
   🎯 精确净涨分：SSS+ +12（距 SSS+ 仅差 0.50%）
```

---

## 🛠️ 已注册的 MCP Tools（6 个）

| 分类 | Tool 名称 | 功能说明 |
| :--- | :--- | :--- |
| **天赋树雷达** | `get_player_talent_tree` | 输出 6 维共有能力评分、DXRating Tag 偏移、B35/B15 地板诊断，并附带 PNG/SVG 圆形雷达图（`ImageContent`）。 |
| **同分段参考** | `get_peer_b50_reference` | 一键生成目标 500-Rating 分段的高频 B35/B15 参考榜，逐首标注个人状态与精确涨分。 |
| **独立分档推分** | `recommend_by_ds_tiers` | 支持 `auto`（自动阶梯 + 小越级可控）与 `custom`（自选 `ds_min`~`ds_max`），支持 `all` / `patch` 补分 / `anti_weakness` 补短板过滤。 |
| **单曲深度体检** | `explain_chart_fit` | 按歌名/别名/ID 深度体检单首谱面的 `ds` / `fit_diff` / `personal_diff` / 个人红利及各评级真实净涨分。 |
| **成绩与底座同步** | `sync_player_data` | 从水鱼、落雪或国服 `SGWCMAID` 二维码更新并持久化最新成绩，按 TTL/ETag 按需刷新谱面宽表。 |
| **偏好与记忆管理** | `manage_user_prefs` | 管理 L2 公开标杆玩家库（`add_peer` / `refresh_peers`）、黑名单谱面与标签、机厅待推歌单。 |

---

## 📦 安装与配置

运行环境要求：**Python 3.11+** 与 [`uv`](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/superguyDiluc/maimai-recommender-mcp.git
cd maimai-recommender-mcp
uv sync
```

<details>
<summary><strong>可选：开启国服机台登录二维码导分（<code>maimai-py</code>）</strong></summary>

```bash
uv sync --extra qr
```

> 项目已锁定 `httpx>=0.28.0,<0.29.0` 以兼容 `maimai-py==1.7.0`。直接传入 `SGWCMAID...` 码串即可使用；如需传入二维码**图片**自动解码，请额外安装 `opencv-python-headless` 或 `pyzbar`。

</details>

### 环境变量配置（`.env`）

复制 `.env.example` 为 `.env` 按需填写：

| 变量名 | 建议程度 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | 可选 | `diving_fish` | 默认成绩源：`diving_fish` 或 `lxns` |
| `DIVING_FISH_USERNAME` | 推荐 | — | 水鱼用户名（查公开 B50） |
| `DIVING_FISH_IMPORT_TOKEN` | 推荐 | — | 水鱼 Import-Token（拉全量成绩，解锁 `patch` 补分榜与高精度画像） |
| `LXNS_FRIEND_CODE` | 可选 | — | 落雪好友码 |
| `LXNS_API_TOKEN` | 可选 | — | 落雪个人 / 开发者 API Token |
| `MCP_TRANSPORT` | 可选 | `stdio` | 传输协议：`stdio` 或 `streamable-http` |
| `MCP_HOST` / `MCP_PORT` | 可选 | `127.0.0.1` / `8765` | `streamable-http` 监听地址与端口 |
| `DATA_DIR` | 可选 | `~/.local/share/maimai-recommender-mcp` | SQLite 数据库与 L3 快照存放目录 |

---

## 🔗 接入 Muse（双 MCP 推荐配置）

建议与 `antinomie1/maimai-mcp` 并行挂载。

### 方式 A：`stdio`（本地默认，推荐）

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

### 方式 B：`streamable-http`（远端 / 独立进程）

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
<summary><strong>L3 静态同分段快照格式（<code>${DATA_DIR}/peer_snapshots/</code>）</strong></summary>

在 `${DATA_DIR}/peer_snapshots/{low}_{high}.json`（例如 `14000_14500.json`）放入如下 JSON，`PeerB50Engine` 会自动识别并与 SQLite 中的 L2 标杆库加权融合：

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

## 🧪 开发与测试

```bash
uv sync --dev
uv run pytest -v
```
