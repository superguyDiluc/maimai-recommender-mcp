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
  <a href="https://github.com/superguyDiluc/maimai-recommender-mcp/actions/workflows/ci.yml"><img src="https://github.com/superguyDiluc/maimai-recommender-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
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
| **🎨 `circle` 精装海报 + 双通道结构化输出** | 4 个核心分析工具均基于 **SVG + `resvg-py`**（Rust 底层 ~0.3–1.2s）生成舞萌经典浅蓝清新风海报（自动拉取**四源兜底真曲绘 + 12h 负缓存**，无中文字体时自动按需下载开源思源黑体 **Noto Sans CJK SC**，超 1.2MB 自动转 WebP）。统一支持 `output_format="both" \| "image" \| "text"`（默认 `"both"`），并透传标准 MCP **`structuredContent`** 供下游零正则消费。 |
| **🕸️ 个人天赋树 & 7 维能力雷达图** | 基于本地全量曲库分位数动态标定（消除高低难度/SD-DX 偏差），从 **点击底力 / 星星滑键 / 长条触控 / 绝赞密度 / 耐力物量 / 高速爆发 / 低中速控准** **7 个维度**画出专属圆形雷达图与代表曲海报；B50-only 局限性提示始终**置顶展示**，`image` 模式返回极简摘要杜绝图/表重复。 |
| **📊 按定数分档推歌（拒绝低分刷屏）** | 每 `0.1` 定数单独成档，自动平滑拆解阶段目标，并结合 14 档全网成绩分布自适应召回（高定数自动切换 `SSS / SS / S+` 率）。`pool="auto"` 自动优先推送**地板更低**的池子，未满 50 首时提示 B35/B15 **剩余空槽数与补槽收益**。 |
| **👥 一键抄同分段 B50 作业** | 想知道同分段或高一点分段的人都在靠哪些歌上分？一键生成 B35 / B15 双区 5 列高频作业海报与清单，并标注**「已进 B50 / 打过可补分 / 还没打过」**。支持添加群友公开账号参考，没加好友也能用全网数据开箱即用。 |
| **🔌 多平台导分、智能分流 & 系统证书** | 支持 **水鱼**、**落雪**（`developer` / `personal`）或 **国服机台登录二维码**（`--extra qr` 已内置 `opencv-python-headless` 与 `ARCADE_PROXY` 代理支持）；内置**双向对称网络分流**（国内直连失败含 `SSL: WRONG_VERSION_NUMBER` 自动 1x 回退代理），并合并系统 CA / `SSL_CERT_FILE` / `CUSTOM_CA_BUNDLE` 与 `certifi`。 |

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
| 「看看我的舞萌天赋树 / 能力雷达图」 | `get_player_talent_tree` | 输出 `1440×920` 浅蓝 `circle` 天赋树海报（7 维雷达 + Tag 偏移 + Top 3 代表曲）、置顶 B50-only 提示与 `structuredContent`。 |
| 「我想冲 15000，推荐几个定数档的歌」<br>「只看 13.7 到 13.8 的 B15 新歌」 | `recommend_by_ds_tiers` | 按每 `0.1` 定数分档推歌，输出 5 列真曲绘海报（`max_tiers` 默认 5）、阶梯进度条与 `structuredContent`；`pool="auto"` 地板低者优先。 |
| 「14500 分段的人 B50 都在打什么歌？」 | `get_peer_b50_reference` | 输出 B35/B15 双区高频作业海报与 `structuredContent`，清晰区分已入 B50 / 可补分 / 未游玩必抄状态。 |
| 「帮我看看《XXX》适不适合我打，能涨几分？」 | `explain_chart_fit` | 输出 `1120×480` 单曲深度体检分享卡（三维定数对比尺 + 涨分测算 + 结论）与 `structuredContent`。 |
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

> 已内置 `maimai-py` 与 `opencv-python-headless`（纯预编译 wheel，无需系统 `libzbar0`），可直接发送国服登录码或二维码图片更新成绩。若云主机 IP 被华立拦截，请在 `.env` 中配置 `ARCADE_PROXY`。

</details>

### 第二步：填写你的查分器账号（`.env`）

复制 `.env.example` 重命名为 `.env`，按你平时用的查分器填写即可（一般填水鱼就够用了）：

| 配置项 | 建议 | 默认值 | 用途说明 |
| :--- | :---: | :--- | :--- |
| `DEFAULT_PROVIDER` | 可选 | `diving_fish` | 默认查分平台：`diving_fish`、`lxns` 或 `arcade_qr` |
| `DIVING_FISH_USERNAME` | 推荐 | — | 你的水鱼用户名（大小写不敏感；读取公开 B50） |
| `DIVING_FISH_IMPORT_TOKEN` | 推荐 | — | 水鱼个人「成绩导入 Token」（可单独填写，解锁全量历史成绩与更准的雷达图） |
| `LXNS_FRIEND_CODE` | 可选 | — | 你的落雪好友码（开发者密钥模式必填） |
| `LXNS_API_TOKEN` | 可选 | — | 落雪 API 密钥 |
| `LXNS_TOKEN_TYPE` | 可选 | `developer` | 落雪密钥类型：`developer`（开发者密钥）或 `personal`（网页个人中心创建的个人 API 密钥） |
| `ENABLE_LXNS_ALIASES` | 可选 | `true` | 是否自动融合落雪免鉴权国服中文别名库（方便搜外号） |
| `DEFAULT_OUTPUT_FORMAT` | 可选 | `both` | 4 个核心工具默认输出通道：`both`（海报 + 文本）｜ `image`（海报 + 极简摘要）｜ `text`（纯文本） |
| `IMAGE_FORMAT` | 可选 | `auto` | 海报图片格式：`auto`（≤ 1.2MB 无损 PNG，超体积自动转 WebP q=90）｜ `png` ｜ `webp` |
| `OUTPUT_DIR` | 可选 | *默认 `DATA_DIR/renders`* | 工具传入 `save_to_file=true` 时的海报落盘目录（POSIX 权限 `0600`） |
| `AUTO_DOWNLOAD_FONTS` | 可选 | `true` | 本机无 CJK 字体时是否自动下载开源 **Noto Sans CJK SC**（SIL OFL 1.1）到 `${DATA_DIR}/assets/fonts/` |
| `CARD_FONT_DIR` | 可选 | — | 自定义字体目录（优先于自动下载和系统字体） |
| `COVER_BASE_URLS` | 可选 | — | 自定义曲绘镜像模板（逗号分隔，支持 `{base_id}` / `{df_id}` / `{df_id_5}` / `{base_id_5}` / `{image_name}`） |
| `NETWORK_MODE` | 可选 | `auto` | 防呆双向网络分流：`auto`（国内直连、失败含 SSL 握手异常自动 1x 回退代理；海外优先代理）｜ `direct` ｜ `proxy_all` |
| `OVERSEAS_PROXY` | 可选 | *自动检测* | 海外及回退代理地址（支持 HTTP / SOCKS5，如 `socks5://127.0.0.1:7897`）；留空自动读取系统 `HTTPS_PROXY`/`ALL_PROXY` |
| `ARCADE_PROXY` | 可选 | *继承回退* | 国服机台二维码专用代理（如家宽代理，用于规避云主机 IP 拦截） |
| `CUSTOM_CA_BUNDLE` | 可选 | — | 企业/代理根证书文件或目录（插件同时自动合并系统 CA、`SSL_CERT_FILE`、`SSL_CERT_DIR` 与 `certifi`） |
| `DIVING_FISH_BASE_URL` / `LXNS_BASE_URL` / `DXRATING_DATA_URL` | 可选 | 官方地址 | 可选反代或国内镜像覆写地址 |
| `RADAR_FONT_PATH` | 可选 | *自动探测* | 自定义单个中文字体文件路径（最高优先级） |
| `QR_ALLOW_LOCAL_FILE` | 可选 | *按传输自动* | 是否允许 `qr_payload` 读本地图片路径（`stdio` 默认 `true`，远端 `streamable-http` 默认 `false` 防任意文件读取） |
| `QR_MAX_IMAGE_BYTES` | 可选 | `5242880` | 二维码图片最大允许体积（字节，默认 5 MiB） |
| `MCP_TRANSPORT` | 可选 | `stdio` | 连接方式：本地用 `stdio`，远端服务用 `streamable-http` |
| `MCP_HOST` / `MCP_PORT` | 可选 | `127.0.0.1` / `8765` | 远端 HTTP 模式下的地址和端口 |
| `MCP_AUTH_TOKEN` | 可选 | — | HTTP 模式的可选访问密钥（设置后需携带 `Authorization: Bearer <token>`；绑定非本机地址时强烈建议开启） |
| `DATA_DIR` | 可选 | `~/.local/share/maimai-recommender-mcp` | 本地成绩、歌单和缓存的保存文件夹（POSIX 下 SQLite 文件权限自动设为 `0600`） |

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
        E1["天赋树引擎\n7 维能力 + 个人体感难度"]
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
