"""运行器模块 - 管理 Playwright 上下文和抓取调度"""

import asyncio
import json
import logging
import time
import signal
from pathlib import Path
from abc import ABC, abstractmethod
from typing import Dict, Optional, Any, AsyncGenerator, List

from playwright.async_api import async_playwright, BrowserContext, Page
from tqdm import tqdm

from .cookies import save_cookies_to_netscape_format, save_cookies_after_login
from .login import check_and_handle_login
from .storage import load_processed_bvs, save_video_info, deduplicate_jsonl
from .downloader import download_video, ShutdownException
from .scraper import (
    detect_view_mode,
    scrape_infinite_videos_with_profile,
    scrape_page_with_profile,
    goto_with_retry,
)
from .config import (
    BASE_URL,
    COOKIE_JSON_FILE,
    DEFAULT_VIDEO_DIR,
    DEFAULT_DATA_FILE,
    LOOP_DELAY_SECONDS,
    MAX_CONSECUTIVE_FAILURES,
    LOAD_TIMEOUT,
    get_default_profile,
    get_profile,
    detect_profile_from_url,
    detect_profile_from_page,
)
from .logger import get_logger, set_global_log_level

logger = get_logger(__name__)


class ScraperTask(ABC):
    """抓取任务基类 - 管理通用的抓取逻辑和生命周期"""
    
    def __init__(self, context: BrowserContext, args, proxy_config: Optional[Dict[str, Optional[str]]] = None, shutdown_event: Optional[asyncio.Event] = None):
        """初始化抓取任务。
        
        Args:
            context: Playwright 浏览器上下文
            args: 命令行参数对象
            proxy_config: 代理配置字典，包含 'playwright' 和 'downloader' 键
            shutdown_event: 用于通知关闭的事件
        """
        self.context: BrowserContext = context
        self.args = args
        self.video_dir = Path(args.dir)
        self.data_file = Path(args.jsonl)
        self.page: Page | None = None
        self.processed_bvs = set()
        self.proxy_config = proxy_config or {"playwright": None, "downloader": None}
        self.shutdown_event = shutdown_event
        self.start_time: float = 0
        
        # 循环控制参数
        self.continuous = getattr(args, 'continuous', False)
        self.loop_delay = getattr(args, 'loop_delay', LOOP_DELAY_SECONDS)
        self.max_runtime = getattr(args, 'max_runtime', float('inf'))
    
    async def setup(self):
        """设置任务 - 创建目录、去重、加载历史数据、创建页面。"""
        logger.info("=== 任务初始化 ===")
        
        # 创建视频目录
        self.video_dir.mkdir(exist_ok=True)
        logger.info(f"视频目录: {self.video_dir}")
        logger.info(f"数据文件: {self.data_file}")
        
        # 数据去重
        logger.info("运行初始数据去重...")
        unique_count = deduplicate_jsonl(self.data_file)
        logger.info(f"数据文件现在包含 {unique_count} 个唯一条目。")
        
        # 加载已处理的视频列表
        self.processed_bvs = load_processed_bvs(self.data_file)
        logger.info(f"已处理 {len(self.processed_bvs)} 个视频。")
        
        # 创建新页面
        self.page = await self.context.new_page()
    
    async def login_and_prepare(self, url: str):
        """登录检查和 Cookie 保存。
        
        Args:
            url: 目标 URL
        """
        logger.info("=== 登录与准备 ===")
        
        if not self.page:
            logger.error("页面未初始化")
            return False
        
        # 导航到目标 URL
        logger.info(f"导航到 {url}...")
        try:
            await self.page.goto(
                url, wait_until="networkidle", timeout=LOAD_TIMEOUT
            )
        except Exception as e:
            logger.error(f"导航到 {url} 失败 {e}")
            return False
        
        # 检查登录状态
        if not await check_and_handle_login(self.page, url):
            logger.error("登录检查失败")
            return False
        
        # 保存 cookies 供 yt-dlp 使用
        logger.info("保存 cookies 供 yt-dlp 使用...")
        cookies = await self.page.context.cookies()
        save_cookies_to_netscape_format(cookies)
        
        # 调用子类钩子方法
        await self.prepare_after_login()
        
        return True
    
    async def prepare_after_login(self):
        """登录后的额外准备 - 子类可覆盖此方法。
        
        例如：额外的滚动加载、页面初始化等。
        """
        pass
    
    async def _handle_batch(self, batch_videos: list) -> int:
        """处理单个批次的视频 - 下载并保存。
        
        Args:
            batch_videos: 视频列表
        
        Returns:
            成功下载的视频数量
        """
        if not batch_videos:
            return 0
        
        logger.info(f"此批找到 {len(batch_videos)} 个新视频。开始下载...")
        max_concurrent = getattr(self.args, 'max_concurrent_downloads', 1)
        success_count = await download_videos_concurrently(
            batch_videos, self.video_dir, self.args.max_resolution, max_concurrent, self.data_file,
            proxy=self.proxy_config.get("downloader"), shutdown_event=self.shutdown_event
        )
        logger.info(f"此批成功下载 {success_count} 个新视频。")
        return success_count
    
    async def execute(self) -> AsyncGenerator[List[dict], None]:
        """执行抓取逻辑 - 由子类实现。
        
        应返回异步生成器，每次 yield 一个视频列表（批次）。
        """
        raise NotImplementedError("子类必须实现 execute() 方法")
    
    async def cleanup(self):
        """清理资源。"""
        if self.page is not None:
            await self.page.close()
    
    async def run(self):
        """运行任务的主流程 - 统一的生命周期管理。"""
        try:
            await self.setup()
            
            # 登录和准备
            target_url = self.get_target_url()
            if not await self.login_and_prepare(target_url):
                return
            
            # 初始化运行时间
            self.start_time = time.time()
            
            # 主循环：支持单次执行或连续循环
            while True:
                # 检查是否收到关闭信号
                if self.shutdown_event and self.shutdown_event.is_set():
                    logger.info("收到关闭信号，正在退出...")
                    break
                
                # 检查运行时间限制
                elapsed_time = time.time() - self.start_time
                if elapsed_time > self.max_runtime:
                    logger.info(f"超过最大运行时间 {self.max_runtime} 秒。退出。")
                    break
                
                # 重新加载已处理的视频列表（用于循环模式）
                if self.continuous:
                    self.processed_bvs = load_processed_bvs(self.data_file)
                    logger.info(f"继续滚动。已处理 {len(self.processed_bvs)} 个视频。")
                
                # 执行抓取逻辑 - 逐批处理
                cycle_videos = 0
                async for batch_videos in self.execute(): # type: ignore
                    if batch_videos:
                        cycle_videos += len(batch_videos)
                        await self._handle_batch(batch_videos)
                
                # 如果不是连续模式，执行一次后退出
                if not self.continuous:
                    break
                
                if cycle_videos == 0:
                    logger.warning("本屏内容未找到新视频。")
                
                # 等待后开始下一周期
                logger.info(f"等待 {self.loop_delay} 秒后开始下一次滚动...")
                if self.shutdown_event:
                    # 使用 asyncio.wait 与 shutdown_event 并发等待
                    sleep_task = asyncio.create_task(asyncio.sleep(self.loop_delay))
                    shutdown_task = asyncio.create_task(self.shutdown_event.wait())
                    done, pending = await asyncio.wait(
                        [sleep_task, shutdown_task],
                        return_when=asyncio.FIRST_COMPLETED
                    )
                    # 取消未完成的任务
                    for task in pending:
                        task.cancel()
                        try:
                            await task
                        except asyncio.CancelledError:
                            pass
                else:
                    await asyncio.sleep(self.loop_delay)
            
        except Exception as e:
            logger.error(f"任务执行出错: {e}", exc_info=True)
        finally:
            await self.cleanup()
    
    def get_target_url(self) -> str:
        """获取目标 URL - 由子类实现。"""
        return BASE_URL


class HomepageScraperTask(ScraperTask):
    """主页连续抓取任务"""
    
    def __init__(self, context: BrowserContext, args, proxy_config: Optional[Dict[str, Optional[str]]] = None, shutdown_event: Optional[asyncio.Event] = None):
        """初始化主页抓取任务 - 设置连续模式。"""
        super().__init__(context, args, proxy_config, shutdown_event)
        # 主页任务默认为连续模式
        self.continuous = True
        self.loop_delay = getattr(args, 'loop_delay', LOOP_DELAY_SECONDS)
        self.max_runtime = getattr(args, 'max_runtime', float('inf'))
    
    def get_target_url(self) -> str:
        """获取目标 URL"""
        return BASE_URL
    
    async def execute(self):  # type: ignore
        """执行抓取逻辑 - 抓取主页视频，返回异步生成器"""
        if not self.page:
            return
        
        # 获取主页的 profile 配置
        profile = get_default_profile('homepage')
        logger.info(f"使用页面配置: {profile.name}")
        
        # 使用异步生成器逐批抓取
        async for batch_videos in scrape_infinite_videos_with_profile(
            self.page, self.processed_bvs, profile,
            max_consecutive_failures=MAX_CONSECUTIVE_FAILURES,
            shutdown_event=self.shutdown_event
        ):
            yield batch_videos


class UploaderScraperTask(ScraperTask):
    """UP 主页面抓取任务"""
    
    def get_target_url(self) -> str:
        """获取目标 URL"""
        return f"https://space.bilibili.com/{self.args.user_id}/video"
    
    async def prepare_after_login(self):
        """登录后的额外准备 - 执行额外滚动以加载更多内容"""
        if not self.page:
            return
        
        logger.info("执行额外滚动以加载更多内容...")
        for _ in range(3):
            await self.page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
            await asyncio.sleep(2)
    
    async def execute(self): # type: ignore
        """执行抓取逻辑 - 抓取 UP 主页面视频，返回异步生成器"""
        if not self.page:
            return
        
        # 获取页面配置
        profile_name = getattr(self.args, 'profile', 'uploader_page')
        if profile_name == 'auto':
            profile = get_profile('uploader_page')
            if profile:
                logger.info(f"自动检测到页面配置: {profile.name}")
            else:
                profile = get_default_profile('uploader_page')
                logger.info(f"使用默认页面配置: {profile.name}")
        else:
            profile = get_default_profile(profile_name)
            logger.info(f"使用指定的页面配置: {profile.name}")
        
        # 使用异步生成器逐页抓取
        async for page_videos in scrape_page_with_profile(self.page, self.processed_bvs, profile, shutdown_event=self.shutdown_event):
            yield page_videos


class UrlScraperTask(ScraperTask):
    """URL 抓取任务 - 支持自动检测页面配置"""
    
    def get_target_url(self) -> str:
        """获取目标 URL"""
        return self.args.url
    
    async def prepare_after_login(self):
        """登录后的额外准备 - 执行额外滚动以加载更多内容"""
        if not self.page:
            return
        
        logger.info("执行额外滚动以加载更多内容...")
        for _ in range(3):
            await self.page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
            await asyncio.sleep(2)
    
    async def execute(self): # type: ignore
        """执行抓取逻辑 - 抓取指定 URL 的视频，返回异步生成器"""
        if not self.page:
            return
        
        # 自动检测页面配置
        profile_name = getattr(self.args, 'profile', 'auto')
        
        if profile_name == 'auto':
            # 先尝试 URL 模式匹配
            detected_profile = await detect_profile_from_url(self.args.url)
            if detected_profile:
                profile = detected_profile
                logger.info(f"根据 URL 模式自动检测到页面配置: {profile.name}")
            else:
                # 再尝试页面特征检测
                detected_profile = await detect_profile_from_page(self.page)
                if detected_profile:
                    profile = detected_profile
                    logger.info(f"根据页面特征自动检测到页面配置: {profile.name}")
                else:
                    # 都没有匹配，使用默认配置
                    profile = get_default_profile('search_result')
                    logger.warning(f"未能自动检测页面配置，使用默认配置: {profile.name}")
        else:
            # 使用指定的配置
            profile = get_default_profile(profile_name)
            logger.info(f"使用指定的页面配置: {profile.name}")
        
        detected_view_mode = await detect_view_mode(self.page)
        
        # if detected_view_mode != profile.view_mode:
        #     logger.warning(f"检测到的页面分页类型 {detected_view_mode} 与 爬取配置定义的类型 {profile.view_mode} 不一致，使用检测到的类型。")
            
        
        # 根据页面配置的视图模式选择抓取函数
        if detected_view_mode == "infinite":
            # 无限滚动模式 - 逐批返回视频
            async for page_videos in scrape_infinite_videos_with_profile(self.page, self.processed_bvs, profile, shutdown_event=self.shutdown_event):
                yield page_videos
        else:  # page mode
            # 分页模式 - 逐页返回
            async for page_videos in scrape_page_with_profile(self.page, self.processed_bvs, profile, shutdown_event=self.shutdown_event):
                yield page_videos


# async def download_videos_synchronously(videos, video_dir, max_resolution, data_file, proxy=None, shutdown_event=None):
#     """同步顺序下载多个视频（非协程方式）。
    
#     Args:
#         videos: 视频列表
#         video_dir: 视频保存目录
#         max_resolution: 最大分辨率
#         data_file: 数据文件路径
#         proxy: 代理服务器地址（可选）
#         shutdown_event: 用于通知关闭的事件（可选）
    
#     Returns:
#         成功下载的视频数量
#     """
#     success_count = 0
#     with tqdm(total=len(videos), desc="下载") as pbar:
#         for video in videos:
#             # 检查是否收到关闭信号
#             if shutdown_event and shutdown_event.is_set():
#                 logger.warning("检测到关闭信号，正在停止下载...")
#                 pbar.set_description_str('终止中')
#                 break
            
#             # 同步下载单个视频
#             success = await download_video(
#                 video["bvid"], 
#                 video_dir, 
#                 max_resolution, 
#                 pbar, 
#                 proxy=proxy, 
#                 shutdown_event=shutdown_event
#             )
            
#             if success:
#                 save_video_info(video, data_file)
#                 success_count += 1
            
#             pbar.update(1)
    
#     return success_count


async def download_videos_concurrently(videos, video_dir, max_resolution, max_concurrent_downloads, data_file, proxy=None, shutdown_event=None):
    """并行下载多个视频。
    
    Args:
        videos: 视频列表
        video_dir: 视频保存目录
        max_resolution: 最大分辨率
        max_concurrent_downloads: 最大并发下载数
        data_file: 数据文件路径
        proxy: 代理服务器地址（可选）
        shutdown_event: 用于通知关闭的事件（可选）
    """
    # # 当并发数为 1 时，使用同步下载方式
    # if max_concurrent_downloads == 1:
    #     logger.info("并发数为 1，使用同步下载模式")
    #     return await download_videos_synchronously(videos, video_dir, max_resolution, data_file, proxy, shutdown_event)
    
    
    logger.info(f"下载并发数为 {max_concurrent_downloads}")
    semaphore = asyncio.Semaphore(max_concurrent_downloads)
    
    async def download_with_semaphore(video, pbar):
        # stopping = shutdown_event and shutdown_event.is_set()
        stopping = False
        async with semaphore:
            success = await download_video(video["bvid"], video_dir, max_resolution, pbar, proxy=proxy, shutdown_event=shutdown_event)
            if success:
                save_video_info(video, data_file)
            # if stopping:
            if shutdown_event and shutdown_event.is_set() \
                and (not stopping):
                pbar.set_postfix_str('')
                stopping = True
                pbar.set_description_str('终止中')
            pbar.update(1)
            return success
    
    success_count = 0
    with tqdm(total=len(videos), desc="下载") as pbar:
        # 创建任务列表
        tasks = [asyncio.create_task(download_with_semaphore(video, pbar)) for video in videos]
        
        if not tasks:
            return 0
        
        # 如果没有 shutdown_event，直接等待所有任务
        if not shutdown_event:
            results = await asyncio.gather(*tasks)
            for result in results:
                if result:
                    success_count += 1
            return success_count
        
        # 使用 asyncio.wait 与 shutdown_event 并发等待
        # 创建一个监听 shutdown_event 的任务
        shutdown_task = asyncio.create_task(shutdown_event.wait())
        
        try:
            # 等待所有下载任务或关闭事件
            done, pending = await asyncio.wait(
                tasks + [shutdown_task],
                return_when=asyncio.FIRST_COMPLETED
            )
            
            # 如果是 shutdown_event 被触发
            if shutdown_task in done:
                logger.warning("检测到关闭信号，正在取消所有下载任务...")
                # 取消所有未完成的下载任务
                for task in tasks:
                    if not task.done():
                        task.cancel()
                    # else:
                    #     success_count += 1
                    
                
                # # 等待所有任务完成（包括被取消的）
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, bool) and result:
                        success_count += 1
            else:
                # 所有下载任务都完成了
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, bool) and result:
                        success_count += 1
        finally:
            # 清理 shutdown_task
            if not shutdown_task.done():
                shutdown_task.cancel()
                try:
                    await shutdown_task
                except asyncio.CancelledError:
                    pass
    
    return success_count




def parse_proxy_config(proxy_str: Optional[str]) -> Dict[str, Optional[str]]:
    """解析代理配置字符串。
    
    支持两种格式：
    1. 单个代理地址：http://127.0.0.1:7890
    2. JSON 格式：{"playwright": "http://...", "downloader": "http://..."}
    
    Args:
        proxy_str: 代理配置字符串
    
    Returns:
        包含 'playwright' 和 'downloader' 键的字典
    """
    if not proxy_str:
        return {"playwright": None, "downloader": None}
    
    # 尝试解析为 JSON
    try:
        config = json.loads(proxy_str)
        if isinstance(config, dict):
            return {
                "playwright": config.get("playwright"),
                "downloader": config.get("downloader")
            }
    except json.JSONDecodeError:
        pass
    
    # 如果不是 JSON，则视为单个代理地址，同时用于 Playwright 和下载器
    return {"playwright": proxy_str, "downloader": proxy_str}


def setup_signal_handlers(shutdown_event: asyncio.Event):
    """设置信号处理器以优雅地关闭程序。
    
    Args:
        shutdown_event: 用于通知程序关闭的事件
    """
    def signal_handler(signum, frame):
        logger.info(f"收到信号 {signum}，正在优雅关闭...")
        shutdown_event.set()
    
    # 在 Windows 上只支持 SIGINT，在 Unix 上支持 SIGINT 和 SIGTERM
    signal.signal(signal.SIGINT, signal_handler)
    try:
        signal.signal(signal.SIGTERM, signal_handler)
    except (AttributeError, ValueError):
        # Windows 上可能不支持 SIGTERM
        pass


async def run(args):
    """主函数 - 根据参数调度抓取。"""
    # 根据 verbose 标志设置日志级别
    if getattr(args, 'verbose', False):
        set_global_log_level(logging.DEBUG)
        logger.debug("已启用详细调试输出")
    
    # 解析代理配置
    proxy_config = parse_proxy_config(getattr(args, 'proxy', None))
    if proxy_config["playwright"]:
        logger.info(f"使用 Playwright 代理: {proxy_config['playwright']}")
    if proxy_config["downloader"]:
        logger.info(f"使用下载器代理: {proxy_config['downloader']}")
    
    # 创建关闭事件
    shutdown_event = asyncio.Event()
    setup_signal_handlers(shutdown_event)
    
    async with async_playwright() as p:
        # 配置浏览器启动参数
        if proxy_config["playwright"]:
            browser = await p.chromium.launch(headless=True, proxy={"server": proxy_config["playwright"]})
        else:
            browser = await p.chromium.launch(headless=True)
        
        # 设置浏览器上下文
        context: BrowserContext
        if COOKIE_JSON_FILE.exists():
            try:
                logger.info("找到现有 cookies。将其加载到新浏览器上下文中。")
                with open(COOKIE_JSON_FILE, "r") as f:
                    storage_state = json.load(f)
                context = await browser.new_context(storage_state=storage_state)
            except (json.JSONDecodeError, FileNotFoundError):
                logger.warning("无法加载 cookies。使用全新上下文启动。")
                context = await browser.new_context()
        else:
            context = await browser.new_context()

        try:
            # 根据参数选择合适的任务类
            task: ScraperTask
            
            if args.user_id:
                # 特定上传者抓取模式
                if args.jsonl == str(DEFAULT_DATA_FILE) and args.dir == str(DEFAULT_VIDEO_DIR):
                    logger.warning("user 模式未指定 --jsonl 和 --dir。")
                    logger.info(f"默认使用 '{DEFAULT_DATA_FILE}' 和 '{DEFAULT_VIDEO_DIR}'。")
                    logger.info("5 秒后开始...")
                    for i in range(5, 0, -1):
                        logger.info(f"{i}...")
                        await asyncio.sleep(1)
                task = UploaderScraperTask(context, args, proxy_config, shutdown_event)
            elif args.url:
                # 直接 URL 抓取模式
                task = UrlScraperTask(context, args, proxy_config, shutdown_event)
            else:
                # 主页连续抓取模式
                task = HomepageScraperTask(context, args, proxy_config, shutdown_event)
            
            # 运行任务
            await task.run()
            
        except Exception as e:
            logger.error(f"发生意外错误: {e}", exc_info=True)
        finally:
            await browser.close()
            logger.info("抓取已完成。")
