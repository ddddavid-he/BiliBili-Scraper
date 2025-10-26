#!/usr/bin/env python3
import asyncio
import argparse

from bilibili_scraper.runner import run
from bilibili_scraper.config import DEFAULT_VIDEO_DIR, DEFAULT_DATA_FILE


def main():
    """解析命令行参数并启动爬虫。"""
    parser = argparse.ArgumentParser(description="Bilibili 爬虫")
    
    # 模式选择
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--user-id",
        type=str,
        help="特定上传者页面的用户 ID。"
    )
    mode_group.add_argument(
        "--url",
        type=str,
        help="从给定 URL 下载视频。与 --user-id 互斥。"
    )
    
    # 数据和视频路径的常用参数
    parser.add_argument(
        "--jsonl",
        type=str,
        default=str(DEFAULT_DATA_FILE),
        help=f"用于视频元数据的 JSONL 文件路径。默认为 '{DEFAULT_DATA_FILE}'。"
    )
    parser.add_argument(
        "--dir",
        type=str,
        default=str(DEFAULT_VIDEO_DIR),
        help=f"用于存储下载视频的目录。默认为 '{DEFAULT_VIDEO_DIR}'。"
    )

    # 主页模式参数
    parser.add_argument(
        "--max-runtime",
        type=int,
        default=14400,  # 4 小时
        help="主页爬虫的最大执行时间（秒）。"
    )
    
    # 常用参数
    parser.add_argument(
        "--max-resolution",
        type=int,
        default=720,
        help="要下载的最大视频分辨率（高度），例如 1080、720。"
    )
    parser.add_argument(
        "--max-concurrent-downloads",
        type=int,
        default=1,
        help="最大并发下载数量。默认为 1。"
    )

    # --url 模式的视图模式参数
    parser.add_argument(
        "--view-mode",
        type=str,
        choices=["auto", "infinite", "page"],
        default="auto",
        help="视图模式: auto (自动检测)、infinite (瀑布视图)、page (分页视图)。默认为 auto。"
    )

    # 页面配置参数
    parser.add_argument(
        "--profile",
        type=str,
        default="auto",
        help="页面配置名称 (profile)。用于指定页面的字段提取规则和检测特征。"
        "可选值: auto (自动检测)、homepage、uploader_page、search_result 或其他自定义配置。"
        "默认为 'auto'（根据 URL 或页面特征自动检测）。",
    )

    # 代理参数
    parser.add_argument(
        "--proxy",
        type=str,
        default=None,
        help="代理服务器地址。可以是单个代理地址（如 http://127.0.0.1:7890），"
        "或 JSON 格式字符串分别为 Playwright 和下载器设置不同代理（如 '{\"playwright\": \"http://...\", \"downloader\": \"http://...\"}'）。"
    )

    # 调试参数
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="启用详细的调试输出。"
    )
    
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
