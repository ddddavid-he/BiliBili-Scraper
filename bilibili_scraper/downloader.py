"""视频下载模块"""
import asyncio
from typing import Dict, Any, Optional
from pathlib import Path
from collections import deque
import threading
import time
import yt_dlp
from .config import (
    BASE_URL, YT_DLP_COOKIE_FILE, 
    MAX_RETRIES, RETRY_DELAY, 
    PBAR_UPDATE_MIN_TIME, SPEED_DEQUE_LEN
)
from .logger import get_logger

logger = get_logger(__name__)


class ShutdownException(Exception):
    """自定义异常，用于在下载过程中发出关闭信号。"""
    pass


def _init_pbar_speed_tracker(pbar):
    """为 pbar 对象初始化速度追踪器，用于多线程下载时的平均速度计算。"""
    if not hasattr(pbar, '_speed_tracker'):
        pbar._speed_tracker = {
            'tasks': {},  # 为每个下载任务（以 bvid 为键）存储速度队列
            'lock': threading.Lock(),
            'last_update_time': 0,
            'update_interval': PBAR_UPDATE_MIN_TIME  # 每n秒更新一次UI
        }


async def download_video(
    bvid: str, 
    video_dir: Path, 
    max_resolution: Optional[int] = None, 
    pbar: Optional[Any] = None, 
    proxy: Optional[str] = None, 
    shutdown_event: Optional[asyncio.Event] = None
) -> bool:
    """使用 yt-dlp 异步下载单个视频到指定目录，支持重试机制。
    
    Args:
        bvid: 视频 BV ID
        video_dir: 视频保存目录
        max_resolution: 最大分辨率
        pbar: 进度条对象
        proxy: 代理服务器地址（如 http://127.0.0.1:7890）
        shutdown_event: 用于通知关闭的事件
    
    Returns:
        bool: 下载是否成功
    """
    video_url = f"{BASE_URL}/video/{bvid}"
    output_template = str(video_dir / f"{bvid}.%(ext)s")

    format_string = "bestvideo+bestaudio/best"
    if max_resolution:
        format_string = f"bestvideo[height<=?{max_resolution}]+bestaudio/best[height<=?{max_resolution}]"

    # 初始化 pbar 的速度追踪器
    if pbar:
        _init_pbar_speed_tracker(pbar)

    def progress_hook(d):
        # 检查是否收到关闭信号
        if shutdown_event and shutdown_event.is_set():
            raise ShutdownException("下载被中断")

        if pbar and d["status"] == "downloading":
            speed = d.get("speed")
            
            # 从文件名中提取 bvid 作为任务的唯一标识
            filename = d.get("filename", "")
            # 假设文件名格式为 ".../{bvid}.ext"，提取 bvid
            bvid = Path(filename).stem if filename else "unknown"
            
            # 为每个下载任务分别维护速度队列
            # 这样可以正确计算多个并发下载的总速度：
            # 总速度 = 任务1的平均速度 + 任务2的平均速度 + ... + 任务N的平均速度
            if speed is not None:
                tracker = pbar._speed_tracker
                with tracker['lock']:
                    if bvid not in tracker['tasks']:
                        tracker['tasks'][bvid] = deque(maxlen=SPEED_DEQUE_LEN)
                    tracker['tasks'][bvid].append(speed)
            
            # 检查是否需要更新UI
            current_time = time.time()
            tracker = pbar._speed_tracker
            with tracker['lock']:
                if current_time - tracker['last_update_time'] >= PBAR_UPDATE_MIN_TIME:
                    # 计算所有活动任务的平均速度之和
                    total_avg_speed = 0
                    for task_speeds in tracker['tasks'].values():
                        if task_speeds:
                            task_avg_speed = sum(task_speeds) / len(task_speeds)
                            total_avg_speed += task_avg_speed
                    
                    if total_avg_speed > 0:
                        total_avg_speed_mbps = total_avg_speed / 1024 / 1024
                        pbar.set_postfix_str(f"{total_avg_speed_mbps:.2f} MB/s")
                    tracker['last_update_time'] = current_time

        elif pbar and d["status"] == "finished":
            # 下载完成时从追踪器中移除该任务
            filename = d.get("filename", "")
            bvid = Path(filename).stem if filename else "unknown"
            tracker = pbar._speed_tracker
            with tracker['lock']:
                tracker['tasks'].pop(bvid, None)

    ydl_opts: Dict[str, Any] = {
        "outtmpl": output_template,
        "format": format_string,
        "cookiefile": str(YT_DLP_COOKIE_FILE),
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "noplaylist": True,
        "logger": logger,
    }
    
    # 如果提供了代理，添加到选项中
    if proxy:
        ydl_opts["proxy"] = proxy
    
    # 实现重试机制
    for attempt in range(MAX_RETRIES):
        try:
            logger.debug(f"开始下载视频: {bvid} (尝试 {attempt + 1}/{MAX_RETRIES})")
            # 在线程池中运行同步的 yt-dlp 代码，避免阻塞事件循环
            result = await asyncio.to_thread(
                _download_video_sync,
                video_url,
                ydl_opts
            )
            if result:
                logger.debug(f"成功下载视频: {bvid}")
                return True
            else:
                if shutdown_event and shutdown_event.is_set():
                    raise ShutdownException("下载被中断")
                logger.warning(f"下载视频 {bvid} 失败 (尝试 {attempt + 1}/{MAX_RETRIES})")
                if attempt < MAX_RETRIES - 1:
                    logger.info(f"等待 {RETRY_DELAY} 秒后重试...")
                    await asyncio.sleep(RETRY_DELAY)
        except ShutdownException:
            # logger.warning(f"下载任务 {bvid} 被中断。")
            return False
        except Exception as e:
            logger.warning(f"下载视频 {bvid} 异常: {e} (尝试 {attempt + 1}/{MAX_RETRIES})")
            if attempt < MAX_RETRIES - 1:
                logger.info(f"等待 {RETRY_DELAY} 秒后重试...")
                await asyncio.sleep(RETRY_DELAY)
            else:
                logger.error(f"下载视频 {bvid} 失败，已达到最大重试次数")
    
    return False


def _download_video_sync(video_url: str, ydl_opts: Dict[str, Any]) -> bool:
    """同步下载视频的辅助函数。"""
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore
            ydl.download([video_url])
        return True
    except ShutdownException as e:
        # logger.warning(e)
        return False
    except Exception as e:
        logger.error(f"yt-dlp 下载失败: {e}")
        return False
