"""页面抓取模块"""
import re
import asyncio
import time
from typing import Literal, Optional
from playwright.async_api import Page
from .logger import get_logger
from .config import PageProfile, MAX_RETRIES, RETRY_DELAY, INFINITE_SCROLL_LOOP_DELAY, INFINITE_SCROLL_MAX_CONSECUTIVE_FAILURES

logger = get_logger(__name__)


async def goto_with_retry(page: Page, url: str, wait_until: Literal["load", "domcontentloaded", "networkidle"] = "networkidle", timeout: int = 60000) -> bool:
    """
    带重试机制的页面导航函数。
    
    Args:
        page: Playwright 页面对象
        url: 目标 URL
        wait_until: 等待条件（"load", "domcontentloaded", "networkidle"）
        timeout: 超时时间（毫秒）
    
    Returns:
        bool: 导航是否成功
    """
    for attempt in range(MAX_RETRIES):
        try:
            logger.debug(f"导航到 {url} (尝试 {attempt + 1}/{MAX_RETRIES})")
            await page.goto(url, wait_until=wait_until, timeout=timeout)
            logger.debug(f"成功导航到 {url}")
            return True
        except Exception as e:
            logger.warning(f"导航到 {url} 失败: {e} (尝试 {attempt + 1}/{MAX_RETRIES})")
            if attempt < MAX_RETRIES - 1:
                logger.info(f"等待 {RETRY_DELAY} 秒后重试...")
                await asyncio.sleep(RETRY_DELAY)
            else:
                logger.error(f"导航到 {url} 失败，已达到最大重试次数")
    
    return False


async def extract_field_from_card(card, field_config):
    """
    从卡片中根据 FieldConfig 提取单个字段值。
    """
    from .config import FieldConfig
    
    value = None
    
    # 尝试各个选择器
    for selector in field_config.selectors:
        try:
            element = await card.query_selector(selector)
            if element:
                if field_config.attr:
                    # 获取属性值
                    value = await element.get_attribute(field_config.attr)
                else:
                    # 获取文本内容
                    value = await element.inner_text()
                
                if value:
                    break
        except Exception:
            continue
    
    # 如果没有找到值，尝试回退策略
    if not value:
        if field_config.fallback == "inner_text":
            try:
                # 用第一个选择器的元素获取内部文本
                element = await card.query_selector(field_config.selectors[0])
                if element:
                    value = await element.inner_text()
            except Exception:
                logger.debug(f"字段 '{field_config.selectors[0]}' 提取失败（回退策略 inner_text）")
        # elif field_config.fallback == "author_hint":
        #     value = author_hint
    
    # 如果仍未找到值，记录调试信息
    if not value:
        logger.debug(f"字段提取失败，尝试的选择器: {field_config.selectors}")
        logger.debug(f"提取内容来自: {card}")
    
    # 应用正则表达式提取
    if value and field_config.pattern:
        match = re.search(field_config.pattern, value)
        if match:
            value = match.group(1)
        else:
            logger.debug(f"正则表达式匹配失败，模式: {field_config.pattern}，值: {value}")
            value = None
    
    # 应用后处理函数
    if value and field_config.processor:
        try:
            value = field_config.processor(value)
        except Exception as e:
            logger.warning(f"后处理函数执行失败: {e}，值: {value}")
            value = None
    
    return value


async def extract_video_info_from_card(card, profile: PageProfile, author_hint=None) -> dict:
    """
    根据 profile 从单个卡片中提取视频信息。
    """
    info = {}
    if author_hint:
        info['author'] = author_hint
    for field_name, field_config in profile.fields.items():
        value = await extract_field_from_card(card, field_config)
        if value:
            info[field_name] = value
    
    return info


async def detect_view_mode(page: Page) -> str:
    """
    自动检测页面视图模式。
    返回: "page" 为分页视图，"infinite" 为无限滚动视图
    """
    try:
        # 检查分页按钮
        pagenation_div = page.locator(".vui_pagenation")
        if await pagenation_div.is_visible():
            logger.info("检测到分页视图")
            return "page"
    except Exception:
        pass
    
    # 默认为无限滚动
    logger.info("检测到瀑布视图（或默认为瀑布视图）")
    return "infinite"


async def scrape_infinite_videos_with_profile(
    page: Page, processed_bvs: set, profile: PageProfile, author_hint=None,
    max_runtime: float = float('inf'), max_consecutive_failures: int = INFINITE_SCROLL_MAX_CONSECUTIVE_FAILURES,
    loop_delay: float = INFINITE_SCROLL_LOOP_DELAY, shutdown_event: Optional[asyncio.Event] = None
):
    """
    使用 profile 配置和无限滚动模式从页面抓取视频。
    这是一个异步生成器，支持循环滚动直到达到时间限制或连续失败次数限制。
    
    Args:
        page: Playwright 页面对象
        processed_bvs: 已处理的视频 BVID 集合
        profile: 页面配置
        author_hint: 作者提示（可选）
        max_runtime: 最大运行时间（秒），默认无限制
        max_consecutive_failures: 最大连续失败次数，默认使用 INFINITE_SCROLL_MAX_CONSECUTIVE_FAILURES
        loop_delay: 循环延迟（秒），默认使用 INFINITE_SCROLL_LOOP_DELAY
        shutdown_event: 用于通知关闭的事件（可选）
    """
    logger.info(f"使用瀑布视图模式抓取（profile: {profile.name}）...")
    logger.info("重新加载页面并滚动加载内容...")
    await page.reload(wait_until="networkidle", timeout=60000)

    start_time = time.time()
    consecutive_failures = 0
    scroll_count = 0

    while True:
        # 检查运行时间限制
        elapsed_time = time.time() - start_time
        if elapsed_time > max_runtime:
            logger.info(f"达到最大运行时间 {max_runtime} 秒，停止抓取。")
            break

        # 检查连续失败次数
        if consecutive_failures >= max_consecutive_failures:
            logger.info(f"连续失败 {consecutive_failures} 次，停止抓取。")
            break

        # 提取视频信息
        logger.info(f"提取第 {scroll_count + 1} 屏信息...")
        video_cards = await page.query_selector_all(profile.card_selector)
        if not video_cards:
            logger.warning(f"未找到任何视频卡片。选择器: {profile.card_selector}")
            logger.debug(f"页面配置: {profile.name}")
            consecutive_failures += 1
            await asyncio.sleep(loop_delay)
            await page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
            scroll_count += 1
            continue

        batch_videos = []
        for card in video_cards:
            info = await extract_video_info_from_card(card, profile, author_hint)

            # 检查必需字段
            required_fields = {"bvid", "title"}
            if profile.author_required:
                required_fields.add("author")

            if required_fields.issubset(info.keys()):
                if info["bvid"] not in processed_bvs:
                    batch_videos.append(info)
                    processed_bvs.add(info["bvid"])
                else:
                    logger.debug(f"重复视频: {info['bvid']} - {info.get('title', 'N/A')}")
            else:
                missing_fields = required_fields - set(info.keys())
                logger.debug(f"视频字段不完整，缺失: {missing_fields}，已提取: {info}")

        # 根据是否找到新视频更新失败计数
        if batch_videos:
            consecutive_failures = 0
            logger.info(f"本屏找到 {len(batch_videos)} 个新视频。")
            yield batch_videos
        else:
            consecutive_failures += 1
            logger.warning(f"当前屏幕内容未找到新视频。连续失败次数: {consecutive_failures}")

        # 滚动到下一页 - 使用可中断的等待
        if shutdown_event:
            sleep_task = asyncio.create_task(asyncio.sleep(loop_delay))
            shutdown_task = asyncio.create_task(shutdown_event.wait())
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
            # 如果是 shutdown_event 被触发，则退出
            if shutdown_task in done:
                logger.info("检测到关闭信号，停止抓取。")
                break
        else:
            await asyncio.sleep(loop_delay)
        
        await page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
        scroll_count += 1




async def scrape_page_with_profile(
    page: Page, processed_bvs: set, profile: PageProfile, author_hint=None, shutdown_event: Optional[asyncio.Event] = None
):
    """
    使用 profile 配置和分页模式从页面抓取视频。
    这是一个异步生成器，每抓取完一页就 yield 该页的视频列表。
    """
    page_num = 1

    author_name = None
    try:
        # 使用新选择器获取作者名
        author_name = await page.locator(".nickname").inner_text()
    except Exception:
        if author_hint:
            author_name = author_hint
        # else:
        #     logger.warning("无法从页面确定作者名。使用'Unknown'。")
        #     logger.debug("选择器 '.nickname' 未找到作者名元素")
        #     author_name = "Unknown"

    if not author_name:
        author_name = author_hint or "Unknown"

    # 初始化页面（仅在开始时加载一次）
    logger.info(f"初始化页面（profile: {profile.name}）...")
    await page.wait_for_load_state("networkidle", timeout=60000)
    try:
        page_num_get = await page.locator('.vui_pagenation-go__count').inner_text()
        if not page_num_get:
            page_num_get = await page.locator('vui_pagenation--btn-num:last-child').inner_text()
        else:
            page_num_get = re.findall(r'共\s+(\d+)\s+页', page_num_get)[0]
        page_num_get = int(page_num_get)
        logger.info(f'共 {page_num_get} 页')
    except Exception as e:
        logger.debug(f"页数信息提取错误：{e}")
        page_num_get = None
        logger.warning("没有找到页数信息")

    while True:
        logger.info(f"正在抓取第 {page_num} 页（profile: {profile.name}）...")

        video_cards = await page.query_selector_all(profile.card_selector)
        if not video_cards:
            logger.warning(f"此页面未找到视频卡片。选择器: {profile.card_selector}")
            logger.debug(f"页面 {page_num}，页面配置: {profile.name}")
            break
        first_info = await extract_video_info_from_card(video_cards[0], profile, author_name)
        first_id = first_info['bvid']
        page_videos = []
        for card in video_cards:
            info = await extract_video_info_from_card(card, profile, author_name)
            
            # 检查必需字段
            # TODO: 这里抓取up主页面直接统一加上作者项，所以这里require fields 直接固定
            required_fields = {"bvid", "title", "author"}
            # if profile.author_required:
            #     required_fields.add("author")
            if required_fields.issubset(info.keys()):
                if info["bvid"] not in processed_bvs:
                    page_videos.append(info)
                    processed_bvs.add(info["bvid"])
                else:
                    logger.debug(f"重复视频: {info['bvid']} - {info.get('title', 'N/A')}")
            else:
                missing_fields = required_fields - set(info.keys())
                logger.debug(f'视频字段不完整，缺失: {missing_fields}，已提取: {info}')

        logger.info(f"此页面找到 {len(page_videos)} 个新视频。")
        
        # 立即 yield 该页的视频列表
        yield page_videos

        # --- 分页处理 ---
        selector = "button.vui_pagenation--btn-side:last-child"
        # selector = "div.vui_pagenation--btns button:nth-child(5):last-child"
        # selector = "vui_button vui_pagenation--btn vui_pagenation--btn-side:last-child"
        next_button = page.locator(selector)
        logger.debug(f'获取到按钮值：{next_button}')

        count = await next_button.count()
        
        if count == 0:
            logger.info("未找到下一页按钮。认为已到达最后一页。")
            logger.debug(f"页面 {page_num}，选择器 {selector} 未找到")
            break
        
        text = await next_button.inner_text()
        if text != '下一页':
            logger.error(f"下一页按钮文本异常：{text}。")
            

        is_disabled = await next_button.is_disabled()
        if is_disabled:
            logger.info("下一页按钮已禁用。已到达最后一页。")
            break

        # 记录当前页面的第一个视频 BVID，用于验证翻页成功
        current_first_bvid = first_id
        # try:
        #     first_card = await page.query_selector(profile.card_selector)
        #     if first_card:
        #         first_info = await extract_video_info_from_card(first_card, profile, author_name)
        #         current_first_bvid = first_info.get("bvid")
        #         logger.debug(f"当前页面首个视频 BVID: {current_first_bvid}")
        # except Exception as e:
        #     logger.debug(f"获取当前页面首个视频失败: {e}")

        # 点击下一页按钮并等待页面加载完成
        logger.debug(f"点击下一页按钮...")
        await next_button.click()
        
        # 并发等待网络空闲和列表内容更新
        try:
            await asyncio.gather(
                page.wait_for_load_state("networkidle", timeout=60000),
                page.wait_for_selector(profile.card_selector, timeout=60000)
            )
        except Exception as e:
            logger.warning(f"等待页面加载失败: {e}")
            break

        

        # 验证页面内容确实发生了变化
        new_first_bvid = None
        try:
            first_card = page.locator(profile.card_selector)
            if first_card:
                first_info = await extract_video_info_from_card(first_card, profile, author_name)
                new_first_bvid = first_info.get("bvid")
                logger.debug(f"翻页后首个视频 BVID: {new_first_bvid}")
        except Exception as e:
            logger.debug(f"获取翻页后首个视频失败: {e}")

        if current_first_bvid and new_first_bvid and current_first_bvid == new_first_bvid:
            logger.warning(f"翻页后页面内容未变化（首个视频 BVID 相同），可能翻页失败。停止抓取。")
            # break

        page_num += 1
        
        if page_num_get:
            if page_num > page_num_get:
                logger.warning(f'翻页次数 {page_num} 超过页面显示总页数 {page_num_get}')
        
        # 分页间隔 - 使用可中断的等待
        if shutdown_event:
            sleep_task = asyncio.create_task(asyncio.sleep(3))
            shutdown_task = asyncio.create_task(shutdown_event.wait())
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
            # 如果是 shutdown_event 被触发，则退出
            if shutdown_task in done:
                logger.info("检测到关闭信号，停止抓取。")
                break
        else:
            await asyncio.sleep(3)
