"""配置文件 - 常量定义"""
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Callable

# --- 基础 URL ---
BASE_URL = "https://www.bilibili.com"

# --- Cookie 文件路径 ---
YT_DLP_COOKIE_FILE = Path(tempfile.gettempdir()) / "bilibili_cookies_yt_dlp.txt"
COOKIE_JSON_FILE = Path("cookies.json")

# --- 主页爬虫默认配置 ---
DEFAULT_VIDEO_DIR = Path("videos/mainpage")
DEFAULT_DATA_FILE = Path("mainpage.jsonl")
LOOP_DELAY_SECONDS = 20  # 秒
MAX_CONSECUTIVE_FAILURES = 5

# --- 无限滚动爬虫配置 ---
INFINITE_SCROLL_LOOP_DELAY = LOOP_DELAY_SECONDS  # 无限滚动循环延迟（秒）
INFINITE_SCROLL_MAX_CONSECUTIVE_FAILURES = MAX_CONSECUTIVE_FAILURES  # 无限滚动最大连续失败次数

# --- 其它配置 ---
QR_CODE_PATH = "./qr.png"

# --- 错误处理与重试配置 ---
LOAD_TIMEOUT = 30000
MAX_RETRIES = 3  # 网络请求的最大重试次数
RETRY_DELAY = 5  # 每次重试之间的延迟时间（秒）
PBAR_UPDATE_MIN_TIME: float = .5  # 进度条更新频率（秒）
SPEED_DEQUE_LEN = 20

# --- 后处理函数示例 ---
def bvid_to_url(bvid: str) -> str:
    """将 BVID 转换为完整的视频 URL"""
    return f"https://www.bilibili.com/video/{bvid}"


# --- 页面配置 ---
@dataclass
class FieldConfig:
    """单个字段的提取配置"""
    selectors: list[str]  # 优先级从高到低的 CSS 选择器列表
    attr: Optional[str] = None  # 要获取的属性，如 "href"；若为 None 则用 inner_text
    pattern: Optional[str] = None  # 正则表达式，用于从属性值或文本中提取
    fallback: Optional[str] = None  # 回退策略: "inner_text"、"author_hint" 等
    processor: Optional[Callable] = None  # 后处理函数，用于处理提取的值


@dataclass
class DetectionRule:
    """页面特征检测规则"""
    url_pattern: Optional[str] = None  # URL 正则匹配（用于 --url 模式自动检测）
    selector: Optional[str] = None  # CSS 选择器特征检测（判断页面是否匹配此配置）


@dataclass
class PageProfile:
    """页面配置"""
    name: str  # 配置名称
    fields: dict[str, FieldConfig]  # 字段名 -> 提取配置
    card_selector: str  # 视频卡片的选择器
    # view_mode: str  # "infinite" 或 "page"
    scroll_times: int = 5  # 无限滚动时的滚动次数
    author_required: bool = True  # 是否必须包含作者字段
    detection: Optional[DetectionRule] = None  # 特征检测规则


def remove_datetime(text: str) -> str:
    delimiter = ' · '
    if delimiter in text:
        return text.split(delimiter)[0]
    else:
        return text

# 定义各页面的配置
PAGE_PROFILES = {
    "homepage": PageProfile(
        name="homepage",
        fields={
            "bvid": FieldConfig(
                selectors=[".bili-video-card__image--link", "a.bili-cover-card"],
                attr="href",
                pattern=r"/(BV[a-zA-Z0-9]+)",
            ),
            "title": FieldConfig(
                selectors=[".bili-video-card__info--tit", ".bili-video-card__title"],
                attr="title",
                fallback="inner_text",
            ),
            "author": FieldConfig(
                selectors=[".bili-video-card__info--author"],
                attr=None,
                fallback="inner_text",
            ),
        },
        card_selector=".bili-video-card",
        # view_mode="infinite",
        scroll_times=1,
        author_required=True,
        detection=DetectionRule(
            url_pattern=r"^https://www\.bilibili\.com/?$",
            # selector=".bili-video-card",
        ),
    ),
    "channel": PageProfile(
        name="channel",
        fields={
            "bvid": FieldConfig(
                selectors=[".bili-video-card__wrap a", "a.bili-cover-card"],
                attr="href",
                pattern=r"/(BV[a-zA-Z0-9]+)",
            ),
            "title": FieldConfig(
                selectors=[".bili-video-card__title"],
                attr="title",
                fallback="inner_text",
            ),
            "author": FieldConfig(
                selectors=[".bili-video-card__author .bili-video-card__text:last-child span"],
                attr='title',
                fallback="inner_text",
                processor=remove_datetime,
            ),
        },
        card_selector=".bili-video-card",
        # view_mode="infinite",
        scroll_times=1,
        author_required=True,
        detection=DetectionRule(
            url_pattern=r"www\.bilibili\.com/c/$",
            selector=".channel-page",
        ),
    ),
    "uploader_page": PageProfile(
        name="uploader_page",
        fields={
            "bvid": FieldConfig(
                selectors=[
                    ".bili-video-card__title a", 
                    "a.bili-cover-card__wrap"]
                ,
                attr="href",
                pattern=r"/(BV[a-zA-Z0-9]+)",
            ),
            "title": FieldConfig(
                selectors=[".bili-video-card__title"],
                attr="title",
                fallback="inner_text",
            ),
            # "author": FieldConfig(
            #     selectors=[".nickname"],
            #     attr=None,
            #     fallback="inner_text",
            # ),
        },
        card_selector=".bili-video-card",
        # view_mode="page",
        scroll_times=0,
        author_required=False,
        detection=DetectionRule(
            url_pattern=r"space\.bilibili\.com",
            selector=".nickname",
        ),
    ),
    "search_result": PageProfile(
        name="search_result",
        fields={
            "bvid": FieldConfig(
                selectors=[".bili-video-card__wrap a"],
                attr="href",
                pattern=r"/(BV[a-zA-Z0-9]+)",
            ),
            "title": FieldConfig(
                selectors=[".bili-video-card__info--tit"],
                attr="title",
                fallback="inner_text",
            ),
            "author": FieldConfig(
                selectors=[".bili-video-card__info--author"],
                attr=None,
                fallback="inner_text",
            ),
        },
        card_selector=".bili-video-card",
        # view_mode="page",
        scroll_times=1,
        author_required=True,
        detection=DetectionRule(
            url_pattern=r"search\.bilibili\.com",
            # selector=".bili-video-card",
        ),
    ),
}


def get_profile(profile_name: str) -> Optional[PageProfile]:
    """根据名称获取页面配置"""
    return PAGE_PROFILES.get(profile_name)


def get_default_profile(profile_name: str) -> PageProfile:
    """获取页面配置，若不存在则返回默认配置"""
    if profile_name in PAGE_PROFILES:
        return PAGE_PROFILES[profile_name]
    # 返回 homepage 作为默认
    return PAGE_PROFILES["homepage"]


async def detect_profile_from_url(url: str) -> Optional[PageProfile]:
    """
    根据 URL 自动检测并返回匹配的页面配置。
    如果没有匹配的配置，返回 None。
    """
    import re

    for profile in PAGE_PROFILES.values():
        if profile.detection and profile.detection.url_pattern:
            if re.search(profile.detection.url_pattern, url):
                return profile
    return None


async def detect_profile_from_page(page) -> Optional[PageProfile]:
    """
    根据页面的 CSS 选择器特征自动检测并返回匹配的页面配置。
    如果没有匹配的配置，返回 None。
    """
    for profile in PAGE_PROFILES.values():
        if profile.detection and profile.detection.selector:
            try:
                element_count = await page.locator(profile.detection.selector).count()
                if element_count > 0:
                    return profile
            except Exception:
                continue
    return None
