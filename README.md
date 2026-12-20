[English](./README.en.md) | **简体中文**

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/hero-mobile-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/hero-mobile-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
    <img src="assets/hero-light.svg" alt="拉片单 ShotSheet：把对标短视频拆成带时间码的分镜表，并导出剪映参考时间线" width="980">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/SuperMarioYL/shotsheet/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/SuperMarioYL/shotsheet/ci.yml?branch=main&style=flat-square&label=tests"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-3DA639?style=flat-square">
  <img alt="Version 0.2.0" src="https://img.shields.io/badge/version-0.2.0-5EEAD4?style=flat-square">
  <img alt="Local first" src="https://img.shields.io/badge/local--first-0F766E?style=flat-square">
</p>

**拉片单（ShotSheet）把一条对标短视频拆成能照拍的分镜表：每镜都有原片时间码、时长、景别、机位、运镜、道具和场景，再按抖音 / 小红书 / 视频号的规则检查字幕安全区与开场钩子，并直接导出一份能进剪映的参考时间线。** 分析、规则校验和导出都在本机跑，不需要登录。只有勾选视觉描述时，每个镜头会向所选视觉接口（火山方舟或阿里云百炼）发送 3 张抽帧 JPEG；不勾选视觉描述则完全本机处理，不向外部接口发送任何画面。

## 为什么做它

照着一条爆款拍第二条，最费时间的不是“看懂”，而是把视频翻译成可执行的拍摄计划。人工做法是暂停、回拖两秒、再暂停，把机位、景别、道具和每镜停多久记下来；一条 60 秒的片子要 1–2 小时，最后得到的还是一页只有自己看得懂的笔记。

逐镜拆解这件事，[rea-video](https://github.com/JuneYaooo/rea-video) 已经先做成了产品。但它的产物 `VIDEO.md` / `report.html` 是写给 Agent 和开发者看的中间格式；创作者拿到手，仍要自己翻译成摄影能照着拍的分镜表。拉片单补的是这一层执行契约：字段固定、每条带 `tc_in`、平台规则有 id、同一套字段可以沉淀成可复用的 Skill（模板库属于后续路线，当前 v0.2.0 未实现）。拆解是别人先做的，我们认；我们多做的是三平台规则、可逐帧对账的时间码，以及剪映工程导出。

## 快速开始

从全新 clone 开始，不需要准备素材：下面的命令会生成一条 6 秒、3 个硬切的竖屏测试片。

```bash
git clone https://github.com/SuperMarioYL/shotsheet.git
cd shotsheet
uv sync

# 生成 3 个镜头的测试片（需要 ffmpeg 命令行）
ffmpeg -y \
  -f lavfi -i "color=c=0x101820:s=540x960:d=2:r=30" \
  -f lavfi -i "color=c=0xf2b134:s=540x960:d=2:r=30" \
  -f lavfi -i "color=c=0x17365f:s=540x960:d=2:r=30" \
  -filter_complex "[0:v][1:v][2:v]concat=n=3:v=1:a=0" \
  -pix_fmt yuv420p demo.mp4

# 切镜、时间码、平台规则，写出 shots.json 与可打印的 shots.html
uv run shotsheet analyze demo.mp4 --platform douyin -o shots.json
```

终端会打印 `3 shots -> shots.json (sheet: shots.html)`。用浏览器打开同目录的 `shots.html`，就是 A4 分镜表。

再打开本地单页界面：

```bash
uv run shotsheet serve
# 浏览器访问 http://127.0.0.1:8787
```

页面里可以直接改景别、机位、运镜、道具与场景。先用「打开已有 shots.json」载入 `analyze` 生成的文件，改动就会立即写回那个文件，页面同时显示当前写入路径；在页面里直接分析的视频结果则写入一个临时 `shots.json`，路径同样会显示出来。每个标签页保存自己最近一次打开或分析得到的 `sheet_path` 并随保存提交：如果另一个标签页或并发分析已经切换了目标，保存返回 409，两个文件都不会被改动。勾选视觉描述需要火山方舟或阿里云百炼的 Key（`ARK_API_KEY` / `DASHSCOPE_API_KEY`），也可以在页面里临时粘贴：粘贴非空 Key 会自动勾选视觉描述；未勾选视觉描述时页面和接口都会明确提示本次已跳过；勾选却没有可用 Key 时不会开始分析。片长超过 3 秒却只检测到 1 镜时，单镜警告会显示在页面提示区。不勾选视觉描述也能只用切镜与规则校验。

## 演示

<p align="center">
  <img src="assets/demo/teardown-60s.gif" alt="60 秒合成片源生成 12 镜分镜表并导出剪映 draft 的演示" width="480">
</p>

上面这支 16 秒 GIF 来自一次真实运行：一条 60 秒、12 个硬切的合成竖屏片源，跑 `analyze` 得到 12 镜，第 1 镜因超过抖音 3 秒钩子窗口收到 1 条警告；随后 `export` 写出 12 个视频段、共 60,000,000 µs 的剪映 draft。GIF 用真实产物（片源帧、`shotlist.html`、`export --dry-run` 输出、实际写入的 draft 目录）合成，不是屏幕录制。

完整命令、输入生成方式、输出计数和限制都记录在 [docs/demo-results.json](docs/demo-results.json)。

## 架构

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/architecture-mobile-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/architecture-mobile-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
    <img src="assets/architecture-light.svg" alt="浏览器单页、FastAPI、五段分析管线和三类输出的架构图" width="980">
  </picture>
</p>

单进程、单目录、无数据库。每个任务一个临时工作目录，跑完可删。

- `pipeline/analyze.py`：`scenedetect` 找镜头边界，并从视频流读取时长与帧率；可选 `faster-whisper` 转写字幕。解码中途失败或时长对象缺少帧数时给出清晰的 `AnalyzeError`（CLI 打印 `error:` 而不是 traceback）；片长超过 3 秒却只有 1 镜时发出警告，网页的 `warnings` 同样会显示它。
- `pipeline/describe.py`：用 `ffmpeg` 在每一镜自己的 `tc_in`/`tc_out` 帧区间内按 15%/50%/85% 抽 3 帧，调用 OpenAI 兼容的视觉接口填景别/机位/运镜/道具/场景，默认豆包，可切通义千问 VL。短镜头和末尾短镜头只采自己区间内的帧，不会因为抽帧越界中断整轮视觉描述。
- `pipeline/rules.py`：只读 `rules/cn-platforms.yaml`，校验时长、开场钩子与计划字幕区，不硬编码平台数字。
- `render/shotlist_html.py`：A4 分镜表，保留时间码、字幕、规则三列；网页内联编辑复用同一份表格标记。
- `render/jianying.py`：把 `tc_in` / `tc_out` 换算成微秒，生成剪映 draft 工程目录。draft id 把平台、画幅、字幕、计划字幕区与素材路径算进哈希；写入先落到同目录临时文件再 `os.replace()` 原子替换，目标目录已有其他工程（包括剪映 10.1 的 `draft_info.json`）或不同 draft id 时拒绝覆盖。

## 处理流程

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/process-mobile-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/process-mobile-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/process-dark.svg">
    <img src="assets/process-light.svg" alt="拖入视频、切镜转写、逐镜描述、平台校验、导出五阶段流程图" width="980">
  </picture>
</p>

每一段都产出可检查的文件，而不是只给一个结尾：`shots.json` 可以 diff，`shots.html` 可以打印，剪映目录可以逐段对回原片。

## 分镜表契约

一份 `ShotSheet` 就是一条视频的拆解记录：

```
ShotSheet
├─ source   file, duration_ms, fps, platform, caption_box
├─ rules    cn-platforms.yaml#douyin | #xiaohongshu | #shipinhao
└─ shots[]
   ├─ index, tc_in "00:00:03:12", tc_out, duration_ms
   ├─ shot_size 特写|近景|中景|全景|远景
   ├─ camera    固定|手持|俯拍|仰拍|平视|过肩
   ├─ movement  推|拉|摇|移|跟|无
   ├─ props[], scene
   └─ caption   text, in_ms, out_ms, safe_area_ok
```

两个约束让质量可核验：每条字段都带 `tc_in`，人能跳回原片那一帧对账；整份 sheet 可 diff，同一条视频改一版，差异直接看得出来。

## 能力与集成

<p align="center">
  <picture>
    <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/capabilities-mobile-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/capabilities-mobile-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/capabilities-dark.svg">
    <img src="assets/capabilities-light.svg" alt="ShotSheet 契约连接本地视频、两个视觉 provider、三套平台规则以及 HTML 与剪映输出" width="980">
  </picture>
</p>

| 能力 | v0.2.0 状态 | 说明 |
| --- | --- | --- |
| 本地文件分析 | 已实现 | mp4 / mov / mkv；v0.2.0 不下载抖音、小红书、视频号链接 |
| 镜头切分与时间码 | 已实现 | `scenedetect` + 真实帧率换算，`tc_in` 可回查原片；单镜结果带警告 |
| 本地 ASR 字幕 | 已实现 | `--transcribe`，首次会下载 faster-whisper 模型 |
| 逐镜视觉描述 | 已实现 | 豆包 `doubao-seed-2-1-pro-260915`，可切通义 `qwen3-vl-plus`；每镜只采自己帧区间内的帧 |
| 三平台规则 | 已实现 | 时长上限、开场钩子、计划字幕区；规则唯一来源是 YAML |
| 网页内联编辑 | 已实现 | 打开已有 `shots.json` 后改动写回该文件；粘贴非空 Key 自动勾选视觉，跳过视觉有提示，过期保存返回 409 |
| A4 分镜表 | 已实现 | `shots.html`，A4 打印版式；12 镜可排在一页 |
| 剪映 draft 导出 | 已实现 | 明文 `draft_content.json`，每镜一段，微秒时间码；原子写入并拒绝覆盖其他工程 |
| CSV 分镜表与 SRT 字幕 | 已实现 | `export --csv` 每镜一行（含景别/机位/运镜/道具/场景/字幕）；`export --srt` 只导出有字幕的镜头，时间来自 `in_ms`/`out_ms` |
| 批量队列 / 共享模板 / 多账号 | 未实现（团队版路线） | 见「付费」 |

## 平台规则与字幕安全区

`src/shotsheet/rules/cn-platforms.yaml` 是平台规则的唯一来源。时长上下限引用平台公开规则页；开场钩子与字幕安全区是社区长期观察的区间，文件里标为 `heuristic`，不是平台公布的精确规范。

计划字幕区默认是 `top 72% / bottom 80% / left 6% / right 88%`，一个 8% 高的横条。这个默认值同时落在抖音、小红书、视频号三套 UI 边距之内，因此不会在默认情况下报越界。计划区本身越出平台安全区时按 `error` 处理；下面的第二条命令因此退出码为 1。CLI 和网页都可以改：

```bash
uv run shotsheet analyze demo.mp4 --platform xiaohongshu --caption-box 70,80,8,86
uv run shotsheet rules shots.json --caption-box 88,100,4,96   # 越界示例，退出码 1
```

诚实说明：v0.2.0 仍无法识别已经烧进画面里的字幕。安全区校验的对象是 `source.caption_box` 这块**计划**字幕区，而不是原片文字的实际包围盒。规则 id 写成 `planned_caption_safe_area` 就是为了不造成误解。

## 导出剪映、CSV 与 SRT

```bash
# 先看计划：画布、轨道、每段的 timeline / source 时间码，不写文件
uv run shotsheet export shots.json --jianying-dir ./jianying --dry-run

# 真正写出 draft 目录，并把源片路径嵌进素材
uv run shotsheet export shots.json --jianying-dir ./jianying --video demo.mp4

# 同时写出给剪辑的 CSV 分镜表和 SRT 字幕
uv run shotsheet export shots.json --jianying-dir ./jianying --csv shotlist.csv --srt captions.srt
```

`--csv` 写出无 BOM 的 UTF-8 分镜表，每个镜头一行，列为 `index,tc_in,tc_out,duration_ms,shot_size,camera,movement,props,scene,caption`；道具用 `; ` 连接，没有的字段留空。`--srt` 从每个镜头的 `caption` 生成 SRT 字幕（时间取 `in_ms`/`out_ms`，格式 `HH:MM:SS,mmm`），没有字幕的镜头跳过；因此没有跑 `--transcribe` 的无声片源会得到空字幕文件。不加这两个参数时导出行为与之前完全一致。

输出是一个剪映 draft root：

```
jianying/
├─ root_meta_info.json
└─ demo-douyin-9x16/
   ├─ draft_content.json
   └─ draft_meta_info.json
```

把 `<draft-name>` 目录复制进剪映的 `com.lveditor.draft` 目录，并把 `root_meta_info.json` 里的 `all_draft_store` 条目合并进该目录的同名文件，即可注册工程。默认 draft 目录名带上平台与画幅（例如 `demo-douyin-9x16`、`demo-xiaohongshu-3x4`），同一条源片分别导出抖音和小红书时不会互相覆盖；draft id 也把平台、画幅、字幕、计划字幕区与素材路径算进哈希。也可以直接把 `--jianying-dir` 指向 `com.lveditor.draft`：工具会按 draft id 合并 `root_meta_info.json`，不会清掉已有工程；如果同名目录里已经有工程文件（包括剪映 10.1 的 `draft_info.json`）或属于另一个 draft id，导出会拒绝覆盖并保持原有文件不变。三个 JSON 都先写到同目录临时文件再原子替换，写入失败不会留下截断文件，重试可以继续。草稿里每个镜头一段，`target_timerange` 与 `source_timerange` 都以微秒记录；没有字幕时只有视频轨，有 ASR 字幕时追加一条文字轨，并按计划字幕区放置。

**目标版本**：明文 `draft_content.json`，`version: 360000`、`new_version: "75.0.0"`，对应剪映专业版 5.x/6.x 读取的格式。**剪映 10.1 把时间线存进加密的 `draft_info.json`，本工具不写、不解密这个文件**，因此不要把这份明文工程当成 10.1 可直接导入的工程。本机装有剪映专业版 10.1.0（`/Applications/VideoFusion-macOS.app`），但它只读写加密工程，所以本次没有把明文 5.x/6.x 工程导入运行中的剪映：m3 的「实测导入」与「切点误差 <200ms」两项验收均为 **UNVERIFIED**。切点时间码是按 `tc_in`/`tc_out` 逐段换算微秒得到的，不依赖估计；兼容性记录见 [docs/demo-results.json](docs/demo-results.json)。

## 付费

v0.2.0 的本地单机版不设付费墙，MIT 开源，拉片、规则校验和导出都可以直接用。收费的是给团队与 MCN 的团队版（规划，未实现）：

| 方案 | 价格 | 包含 |
| --- | --- | --- |
| 本地版 v0.2.0 | 免费 | 单机分析、逐镜编辑、三平台规则、HTML 与剪映导出 |
| 团队版（规划） | ¥299 / 月 / 团队 | 5 个席位、500 条/月、批量队列（20 条/次）、共享模板库、多账号并行 |
| 团队版年付（规划） | ¥2,990 / 年 | 同上，超出部分 ¥0.6 / 条 |
| 试点代拆 | ¥1,500 / 次 | 用你们的 10 条爆款做一次批量代拆，交付分镜表 HTML + 剪映工程 |

团队版部署在腾讯云轻量 2C4G 上，走微信支付商户号收款。最小成交路径不是让团队先注册 SaaS，而是先把这批片子拆完、确认能拍，再谈私有部署或按月续用。当前本地版不出售账号体系、云端上传或模板市场；这些承诺留到团队版真正实现时再说。

## 路线图

- **v0.2.0（当前）**：本地切镜、时间码、可选 ASR、逐镜视觉描述、三平台规则、网页内联编辑、A4 分镜表、剪映明文 draft 导出；网页单镜警告、粘贴 Key 自动勾选视觉、保存 409 保护与剪映原子写入。
- **团队版（规划，未实现）**：批量队列（20 条/次）、共享模板库、MCN 多账号并行、托管上传；对应上面的团队版价格。
- **暂不承诺**：从平台链接直接下载、BGM/卡点分析、自动套剪映特效与转场、模板市场。当前本地版的边界就是本地文件进、可拍物料出。

## 已知限制

- 视觉模型的景别、机位、道具判断会错。所以每个单元格都能改，每条都能回查 `tc_in`；价值是把 1–2 小时的逐帧暂停降到 10 分钟核对，不是替代创作者判断。
- v0.2.0 只吃本地文件，不处理平台链接下载与合规问题。
- 无法定位原片里已经烧进画面的字幕；字幕安全区只校验计划字幕区。
- 片长超过 3 秒却只检测到 1 镜时会给出警告；它只是提示，不保证漏掉的切点已经被找回。
- 剪映导出面向明文 `draft_content.json` 的版本；10.1 的加密 `draft_info.json` 不在范围内。
- 平台规则里的钩子窗口与安全区是社区经验值，平台改版后需要改 YAML；`duration_s` 来自公开规则页，但发布时仍以发布页提示为准。
- 在 macOS 上同时加载 `scenedetect`/PyAV 和系统 `libavdevice` 时，stderr 可能出现 `objc[...]: Class ... is implemented in both ...` 的重复类警告。这是动态库加载提示，不影响切镜或导出结果。

## 开发

```bash
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

测试覆盖 schema、时间码换算、ASR 合并、平台规则、网页写入、剪映 JSON 结构、微秒时间码与确定性输出；视频相关测试用 ffmpeg 生成小片源，缺 ffmpeg 时跳过。

<p align="center"><sub><a href="./LICENSE">MIT</a> © 2026 SuperMarioYL</sub></p>
