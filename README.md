<div align="center">

# 🎯 maimai-recommender-mcp

**舞萌 DX（maimai DX）私人上分教练 · AI 推分扩展插件**

*A personal **maimai DX** rating-push coach MCP extension — talent radar, peer B50 staples, and tailored song lists.*

<p>
  <a href="README.md"><strong>简体中文</strong></a>
  &nbsp;·&nbsp;
  <a href="README_EN.md">English</a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-2.0%2B-6366F1?style=flat-square&logoColor=white" alt="MCP 2.0+" />
  <img src="https://img.shields.io/badge/Data-水鱼%20%7C%20落雪%20%7C%20DXRating-0EA5E9?style=flat-square" alt="Data Sources" />
  <img src="https://img.shields.io/badge/Tests-132%20passed-22C55E?style=flat-square" alt="Tests" />
  <img src="https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square" alt="License: MIT" />
</p>

</div>

---

<a id="overview"></a>
## ✨ 简介 / Overview

- **中文**：这是一个给 AI 助手（如 **Muse** 等支持 MCP 的工具）装上的**舞萌 DX 个性化上分插件**。平时查分、看 B50 图可以交给基础查分插件（如 [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)），而本插件专门回答去机厅前最纠结的问题——**「按我现在的水平和手感，下一把打什么歌最容易涨分？」**
- **English**: A personal **maimai DX** rating-push plugin for **Muse** or any MCP-compatible AI assistant. Pair it with a base lookup plugin (like [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp)) for score cards, while this extension helps you decide **what charts to play next** based on your strengths, weaknesses, and target rating.

> [!TIP]
> **算分绝不糊弄，选歌更懂手感**
> - **涨分怎么算？** 严格按游戏内**官方定数**计算，打到 `SS+ / SSS / SSS+` 能净涨几分，和机台结算分毫不差。
> - **推歌怎么排？** 综合全网玩家真实打歌难度 + 你的个人强弱项（擅长什么就优先推、怕什么就帮你避坑），挑出最适合**你**的吃分曲。

---

## 📑 目录导航

- [✨ 简介 / Overview](#overview)
- [🚀 核心功能](#features)
- [💬 实际效果示例](#preview)
- [🛠️ AI 可以帮你做什么（8 大工具）](#tools)
- [📦 快速上手（安装与配置）](#setup)
- [🔗 接入 Muse 教程](#muse)
- [🧩 进阶与开发者说明](#advanced)
- [📄 鸣谢、协议与免责声明](#license-disclaimer)

---

<a id="features"></a>
## 🚀 核心功能

| 功能模块 | 能为你做什么 |
| :--- | :--- |
| **🕸️ 个人天赋树 & 能力雷达图** | 根据你打过的歌，从 **点击底力 / 星星滑键 / 长条触控 / 绝赞抗压 / 耐力物量 / 速度节奏** 六个维度画出专属**圆形能力雷达图**，并结合社区谱面标签，一眼看清你擅长什么、怕什么配置。 |
| **📊 按定数分档推歌（拒绝低分刷屏）** | 每 `0.1` 定数单独成档，先挑出全网公认好打的歌，再按你的个人手感重排，并直接标出打到 `SSS` / `SSS+` 各能净涨几分。<br>• **自动阶梯模式**：直接说「我想冲 15000」，即使现在才 10000 分，也会自动拆出合理的近期阶段目标，允许适度小越级，不强推打不动的高难曲。<br>• **自选区间模式**：想精准刷某几档（例如「只看 `13.6 ~ 13.8` 的新歌」），一句话直达。 |
| **👥 一键抄同分段 B50 作业** | 想知道同分段或高一点分段的人都在靠哪些歌上分？一键列出该分段出现频率最高的 B35 / B15 热门吃分曲，并自动对照你的成绩标出**「已进 B50 / 打过可补分 / 还没打过」**。支持添加群友或大佬的公开查分账号一起参考，没加好友时也能直接用全网数据开箱即用。 |
| **🔌 多平台导分 & 本地记忆** | 支持从 **水鱼查分器**、**落雪查分器** 或 **国服机台登录二维码** 更新成绩，最新成绩会自动保存在本地，平时聊天问歌秒出结果。还可以随时让 AI 帮你**拉黑讨厌的歌/谱面类型**，或把今晚想打的歌存成**机厅待推歌单**。 |

---

<a id="preview"></a>
## 💬 实际效果示例

跟 AI 说一句 **“我现在 14300，帮我推荐冲 15000 的歌”**，你会看到类似这样清晰的回复：

```text
当前 B35 地板：287 ｜ B15 地板：285 ｜ 阶段目标：15000 ｜ 推荐区间：13.1 ~ 13.8

【13.8 档】🟠 小越级冲刺档
1. OMAKENO Stroke [MAS DX / 新旧：B35] — 未游玩 | 官方 13.8 / 全网体感 13.32 / 你的体感 12.72 | 全网 SSS+ 率 56%
   🎯 涨分收益：SS+ +2 ｜ SSS +11 ｜ SSS+ +23

【13.7 档】🟠 小越级冲刺档
1. CiRCLE CAMPAiGN [MAS DX / 新旧：B15] — 未游玩 | 官方 13.7 / 全网体感 13.27 / 你的体感 12.68 | 全网 SSS+ 率 60%
   🎯 涨分收益：SS+ +2 ｜ SSS +10 ｜ SSS+ +23

【13.3 档】🔵 主力推分档
1. ローリンガール [MAS DX / 新旧：B15] — 当前 100.00%（差一点补分）| 官方 13.3 / 全网体感 12.86 / 你的体感 12.22
   🎯 涨分收益：SSS+ +12（距离 SSS+ 仅差 0.50%）
```

---

<a id="tools"></a>
## 🛠️ AI 可以帮你做什么（8 大工具）

接入后你只需要用自然语言聊天，AI 会自动调用对应的功能：

| 你可以对 AI 说… | 对应功能 | 作用说明 |
| :--- | :--- | :--- |
| 「看看我的舞萌天赋树 / 能力雷达图」 | `get_player_talent_tree` | 分析你的六维强弱项、B35/B15 地板缺口，并直接生成一张高清圆形雷达图。 |
| 「我想冲 15000，推荐几个定数档的歌」<br>「只看 13.7 到 13.8 的 B15 新歌」 | `recommend_by_ds_tiers` | 按每 `0.1` 定数分档推歌；支持自动阶段目标、自选定数区间、专挑差一点的补分曲，或专练短板曲。 |
| 「14500 分段的人 B50 都在打什么歌？」 | `get_peer_b50_reference` | 一键生成目标分段的高频 B35 / B15 参考榜，并标注你哪些已经打过、哪些还没吃分。 |
| 「帮我看看《XXX》适不适合我打，能涨几分？」 | `explain_chart_fit` | 单曲深度体检：告诉你这首歌算不算水谱、贴不贴合你的手感、打到各个评级能净涨多少分。 |
| 「同步一下我最新的水鱼 / 落雪成绩」<br>「用这个国服二维码更新我的成绩」 | `sync_player_data` | 从水鱼、落雪或国服登录二维码更新本地保存的最新成绩与曲库数据。 |
| 「把群友 xxx 加进参考榜 / 刷新标杆玩家成绩」 | `manage_peer_group` | 查看、添加、移除并刷新同分段参考好友（L2 标杆玩家）的公开 B50。 |
| 「把这首歌 / 某类标签拉黑别再推了」 | `manage_blacklist` | 查看、拉黑或取消拉黑不想打的曲目和社区谱面标签（如错位、纵连、体力谱等）。 |
| 「把今晚想打的歌存成歌单 / 标记这首打完了」 | `manage_playlists` | 查看、保存、更新打卡进度或删除你的机厅待推歌单。 |

---

<a id="setup"></a>
## 📦 快速上手（安装与配置）

需要提前安装 **Python 3.11+** 和 [`uv`](https://docs.astral.sh/uv/)（极速 Python 环境管理工具）。

### 第一步：下载并安装依赖

```bash
git clone https://github.com/superguyDiluc/maimai-recommender-mcp.git
cd maimai-recommender-mcp
uv sync
```

<details>
<summary><strong>可选：开启“国服登录二维码直接更新成绩”功能</strong></summary>

```bash
uv sync --extra qr
```

> 安装后可直接发送国服机台登录二维码内容来更新成绩；如果想直接发二维码**图片**让插件自动识别，请再额外安装 `opencv-python-headless` 或 `pyzbar`。

</details>

### 第二步：填写你的查分器账号（`.env`）

复制 `.env.example` 重命名为 `.env`，按你平时用的查分器填写即可（一般填水鱼就够用了）：

| 配置项 | 建议 | 默认值 | 用途说明 |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | 可选 | `diving_fish` | 默认查分平台：`diving_fish`（水鱼）或 `lxns`（落雪） |
| `DIVING_FISH_USERNAME` | 推荐 | — | 你的水鱼用户名（读取公开 B50） |
| `DIVING_FISH_IMPORT_TOKEN` | 推荐 | — | 水鱼个人「成绩导入 Token」（填上后能读全量历史成绩，解锁“差一点补分榜”和更准的雷达图） |
| `LXNS_FRIEND_CODE` | 可选 | — | 你的落雪好友码（用落雪时填写） |
| `LXNS_API_TOKEN` | 可选 | — | 落雪个人 API 密钥 |
| `MCP_TRANSPORT` | 可选 | `stdio` | 连接方式：本地用 `stdio`，远端服务用 `streamable-http` |
| `MCP_HOST` / `MCP_PORT` | 可选 | `127.0.0.1` / `8765` | 远端 HTTP 模式下的地址和端口 |
| `MCP_AUTH_TOKEN` | 可选 | — | HTTP 模式的可选访问密钥（设置后需携带 `Authorization: Bearer <token>`；绑定非本机地址时强烈建议开启） |
| `DATA_DIR` | 可选 | `~/.local/share/maimai-recommender-mcp` | 本地成绩、歌单和缓存的保存文件夹 |

---

<a id="muse"></a>
## 🔗 接入 Muse 教程

推荐与基础查分插件 [`antinomie1/maimai-mcp`](https://github.com/antinomie1/maimai-mcp) 一起挂载，体验最完整。

### 方式 A：本地直连（最简单，推荐）

在 Muse 的 MCP 配置文件中加入以下片段（把路径和账号换成你自己的）：

```json
{
  "mcpServers": {
    "maimai-recommender": {
      "command": "uv",
      "args": [
        "--directory",
        "/你的本地路径/maimai-recommender-mcp",
        "run",
        "maimai-recommender-mcp"
      ],
      "env": {
        "DEFAULT_PROVIDER": "diving_fish",
        "DIVING_FISH_USERNAME": "你的水鱼用户名",
        "DIVING_FISH_IMPORT_TOKEN": "你的水鱼ImportToken"
      }
    }
  }
}
```

### 方式 B：独立服务模式（适合远端 Muse）

先在终端启动服务：

```bash
MCP_TRANSPORT=streamable-http MCP_HOST=127.0.0.1 MCP_PORT=8765 uv run maimai-recommender-mcp
```

再在 Muse 中填写地址：

```json
{
  "mcpServers": {
    "maimai-recommender": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

> **远程暴露安全提示**：仅在本机 `127.0.0.1` 使用时默认免密零配置；如果需要监听 `0.0.0.0` 或部署到公网/局域网，请务必设置环境变量 `MCP_AUTH_TOKEN`，并在客户端请求头中带上 `Authorization: Bearer <你的密钥>`。

> **首次使用小贴士**：接好后先对 AI 说一句 **「帮我同步一下舞萌数据」**，等几秒拉完曲库和最新成绩后，就可以随时查雷达图、抄同分段作业和要推分歌单啦！

---

<a id="advanced"></a>
## 🧩 进阶与开发者说明

<details>
<summary><strong>点击展开：系统架构图、自定义同分段快照格式与单元测试</strong></summary>

### 架构总览

```mermaid
flowchart LR
    Agent["Muse / MCP Client"] --> Base["基础查分 MCP\n查分 / B50 出图 / 牌子"]
    Agent --> Ext["maimai-recommender-mcp\n天赋树 / 同分段参考 / 分档推分"]

    subgraph Sources["外部数据源（统一适配转换）"]
        S1["水鱼 Diving-Fish\n曲库 / 拟合定数 / 全网分布 / 成绩"]
        S2["DXRating\n社区谱面风格标签 / 曲目别名"]
        S3["落雪 LXNS\n曲库 / B50 / 全量成绩"]
        S4["国服机台二维码\n登录码同步成绩"]
    end

    subgraph Core["本地存储与分析引擎"]
        DB[("本地 SQLite\n曲库宽表 / 离线最新成绩\n参考好友 / 黑名单 / 歌单")]
        E1["天赋树引擎\n六维能力 + 个人体感难度"]
        E2["同分段参考引擎\n参考好友 + 静态快照 + 全网兜底"]
        E3["分档推荐引擎\n自动阶梯 + 每 0.1 定数排序"]
        Viz["雷达图渲染\n高清 PNG / SVG"]
    end

    S1 & S2 & S3 & S4 --> DB
    DB <--> E1 & E2 & E3
    E1 --> E3
    E1 --> Viz
    E2 --> E3
    Ext <--> Core
```

### 导入自定义同分段统计快照（可选）

如果你有自己整理好的某分段高频 B50 统计 JSON，可以放到 `${DATA_DIR}/peer_snapshots/{下限}_{上限}.json`（例如 `14000_14500.json`），插件会自动读取并参与参考榜生成：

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

### 本地开发与运行测试

```bash
uv sync --dev
uv run pytest -v
```

</details>

---

<a id="license-disclaimer"></a>
## 📄 鸣谢、协议与免责声明

### 数据来源与致谢

- **Data from [DXRating](https://dxrating.net)**（[`gekichumai/dxrating`](https://github.com/gekichumai/dxrating)）：提供社区谱面风格标签与曲目别名数据。
- **[水鱼查分器（Diving-Fish）](https://www.diving-fish.com/maimaidx/prober/)**：提供曲库定数、拟合定数与全网成绩分布统计，以及公开查分/成绩同步接口。
- **[落雪咖啡屋（LXNS）](https://maimai.lxns.net/)**：提供国服查分与成绩同步接口。
- **[`TrueRou/maimai.py`](https://github.com/TrueRou/maimai.py)**（Apache-2.0）：作为可选依赖（`--extra qr`）支持国服二维码导分能力。

### 版权与非官方声明

- 舞萌 DX（maimai DX）相关的曲目名称、谱面信息、游戏机制与商标版权均归 **SEGA** 及各自原版权方所有。
- 本项目为非官方粉丝辅助工具，与 SEGA 或华立科技无任何官方关联。

### 使用合规与隐私提示

- **请区分开源协议与平台服务条款**：国服登录二维码导分功能（`--extra qr`）在开源协议上完全合规，但其面向的是非公开机台接口，**仅限个人自用同步本人成绩**，切勿将其用于批量抓取、高频刷接口或对外提供公开代理服务。
- 请妥善保管 `.env` 中的个人 Token、API 密钥以及本地 SQLite 中保存的凭证文件，避免泄露。

### 开源协议

本项目源代码基于 **[MIT License](LICENSE)** 开源。
