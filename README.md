# Bilibili 视频爬虫

一个基于 Playwright 与 yt-dlp 的 Bilibili 视频采集工具，支持多种抓取场景、自动化 Cookie 处理、断点续传以及并发下载。

## 功能亮点

- **多模式支持**：首页监控、指定 UP 主主页、任意 URL 页面（分区、搜索结果、收藏夹等）。
- **自动页面识别**：`--profile auto` 与页面特征检测相结合，自动选择合适的字段提取规则。
- **并发下载与速度统计**：`--max-concurrent-downloads` 控制同时下载数量，进度条实时汇总总下载速度。
- **断点续爬与去重**：启动时自动去重 JSONL 数据文件，并跳过已处理过的 BV 号。
- **优雅关闭**：内置信号监听与协程事件，确保中断时能安全终止下载并关闭浏览器。
- **可定制配置文件**：`bilibili_scraper/config.py` 暴露了默认目录、重试策略、滚动逻辑与页面解析配置，便于按需调整。
- **扫码登录与 Cookie 持久化**：统一处理二维码登录并保存为 JSON 与 Netscape 格式，方便后续运行与 yt-dlp 共用。

## 快速开始

### 环境准备

本项目使用 `uv` 管理 Python 环境与依赖。

```bash
# 安装依赖
uv sync

# 安装 Playwright 浏览器二进制
uv run playwright install
```

扫码登录依赖终端显示二维码，需安装 `zbar`：

- **macOS**
  ```bash
  brew install zbar
  ```
- **RHEL / CentOS / Fedora**
  ```bash
  dnf install zbar-devel
  ```
- **Debian / Ubuntu**
  ```bash
  sudo apt install libzbar-dev
  ```

### 运行脚本

```bash
uv run main.py [参数...]
```

首次运行建议显式指定输出目录与 JSONL 文件，方便区分不同任务。

## 命令行参数

| 参数 | 说明 | 默认值 | 适用模式 |
| --- | --- | --- | --- |
| `--user-id <UID>` | 指定 UP 主用户 ID，抓取其主页视频。与 `--url` 互斥。 | 无 | UP 主模式 |
| `--url <URL>` | 抓取任意视频聚合页面（如分区、搜索、收藏夹）。与 `--user-id` 互斥。 | 无 | URL 模式 |
| `--jsonl <路径>` | 视频元数据输出文件（JSON Lines）。 | `mainpage.jsonl` | 全部 |
| `--dir <目录>` | 视频文件输出目录。 | `videos/mainpage/` | 全部 |
| `--max-runtime <秒>` | 主页监控的最长运行时间，达到后自动退出。 | `14400` (4 小时) | 首页模式 |
| `--max-resolution <高度>` | 下载的最大分辨率（如 720、1080）。 | `720` | 全部 |
| `--max-concurrent-downloads <数量>` | 同时下载的视频数，需结合带宽与磁盘性能合理设置。 | `1` | 全部 |
| `--view-mode {auto,infinite,page}` | 手动指定页面视图类型，通常保持 `auto` 即可。 | `auto` | URL 模式 |
| `--profile <名称>` | 指定页面提取配置；`auto` 将根据 URL 和页面特征自动检测。 | `auto` | UP 主 / URL 模式 |
| `--proxy <配置>` | 代理设置。支持单一地址（`http://127.0.0.1:7890`）或 JSON 字符串 `{"playwright":"...", "downloader":"..."}`。 | 无 | 全部 |
| `--verbose` | 输出更详细的调试日志。 | 关闭 | 全部 |

> **注意**：当 `--user-id` 与 `--url` 均未指定时，程序进入首页监控模式并持续运行。

### 典型场景

```bash
# 首页监控模式：持续抓取首页刷新出的新视频
uv run main.py --jsonl data/homepage.jsonl --dir videos/homepage --max-runtime 7200

# UP 主全部视频：一次性抓取指定 UP 主的历史视频
uv run main.py --user-id 476704454 --jsonl data/uploader.jsonl --dir videos/uploader --max-concurrent-downloads 3

# URL 页面：抓取搜索结果页面
uv run main.py --url "https://search.bilibili.com/all?keyword=React" --jsonl data/search.jsonl --dir videos/search --max-concurrent-downloads 2
```

## 运行流程概览

1. **初始化**：创建输出目录、对 JSONL 文件去重、加载已处理过的 BV 集合。
2. **浏览器上下文**：如存在 `cookies.json`，直接作为 Storage State 载入；否则创建全新上下文。
3. **登录检测**：访问目标页面，若需要登录则显示二维码并等待扫码。成功后保存 Cookie（JSON 与 Netscape 格式）。
4. **页面抓取**：
   - 主页模式：按 `LOOP_DELAY_SECONDS` 周期循环滚动首页；超过 `--max-runtime` 或收到中断信号后退出。
  - UP 主 / URL 模式：检测页面视图模式（分页/瀑布流），并据此选择 `scrape_page_with_profile` 或 `scrape_infinite_videos_with_profile`。
  - 全部模式都会跳过已抓取的视频，支持重复运行。
5. **下载任务**：按照 `--max-concurrent-downloads` 并发下载，进度条展示总下载速度，保存成功条目到 JSONL。
6. **优雅退出**：监听 `SIGINT` / `SIGTERM`，在中断时通知下载协程停止并关闭浏览器。

## 登录与 Cookie 处理

- `bilibili_scraper/login.py` 负责检测登录状态与二维码交互。
- 登录成功后会保存：
  - `cookies.json`：Playwright Storage State，供下次启动直接复用。
  - `bilibili_cookies_yt_dlp.txt`：Netscape 格式，供 yt-dlp 下载器使用。
- 若目标页面受限，需要扫码后才能继续抓取。

## 代理与调试

- `--proxy` 支持分别为 Playwright 与下载器设置代理，或统一使用同一地址。
- 当启用 `--verbose` 时，日志等级提升至 `DEBUG`，便于排查选择器失效、翻页异常等问题。
- 日志统一输出到标准输出，可按需重定向到文件。

## 可自定义配置（`bilibili_scraper/config.py`）

`config.py` 是用户可以安全修改的配置文件，包含：

- **目录与文件默认值**：`DEFAULT_VIDEO_DIR`、`DEFAULT_DATA_FILE` 等。
- **爬取节奏**：`LOOP_DELAY_SECONDS`、`INFINITE_SCROLL_LOOP_DELAY`、`MAX_CONSECUTIVE_FAILURES` 等。
- **网络重试策略**：`LOAD_TIMEOUT`、`MAX_RETRIES`、`RETRY_DELAY`。
- **Cookie 路径**：`YT_DLP_COOKIE_FILE`、`COOKIE_JSON_FILE`。
- **页面配置 `PAGE_PROFILES`**：定义各类页面的字段提取规则。

自定义 profile 示例：

```python
from bilibili_scraper.config import PAGE_PROFILES, PageProfile, FieldConfig

PAGE_PROFILES["my_channel"] = PageProfile(
    name="my_channel",
    fields={
        "bvid": FieldConfig(
            selectors=[".my-card a"],
            attr="href",
            pattern=r"/(BV[a-zA-Z0-9]+)",
        ),
        "title": FieldConfig(
            selectors=[".my-card__title"],
            attr="title",
            fallback="inner_text",
        ),
        "author": FieldConfig(
            selectors=[".my-card__author"],
            fallback="inner_text",
        ),
    },
    card_selector=".my-card",
    scroll_times=2,
    author_required=True,
)
```

运行时通过 `--profile my_channel` 即可启用该配置。

## 数据输出

- JSONL 文件中每行记录一个视频元数据对象（默认字段：`bvid`、`title`、`author`）。
- 视频文件以 `BV` 编号命名，便于与 JSONL 数据对应。
- 可在外部脚本中继续分析 JSONL，例如统计下载数量或制作索引。

## 常见问题

- **二维码无法显示或登录失败**：确认终端支持显示二维码，必要时重新安装 `zbar`，或删除旧的 `cookies.json` 重试。
- **页面字段提取为空**：可能是 B 站页面结构更新，需调整 `PAGE_PROFILES` 中的选择器或正则表达式。
- **下载速度观察不准确**：可在 `config.py` 中调整 `PBAR_UPDATE_MIN_TIME`，或适当减少并发以提升单任务速度。
- **翻页停滞**：日志中如出现“翻页后页面内容未变化”，需更新 profile 中的分页按钮选择器或翻页逻辑。

欢迎根据业务需求扩展配置与抓取流程，如要提交 PR，请附带相应的配置说明与使用示例。祝抓取顺利！
