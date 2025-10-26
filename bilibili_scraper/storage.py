"""数据存储模块"""
import json
from pathlib import Path
from .logger import get_logger

logger = get_logger(__name__)


def load_processed_bvs(data_file: Path):
    """从指定的数据文件加载已处理的 BV ID。"""
    processed_bvs = set()
    if data_file.exists():
        with open(data_file, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    data = json.loads(line)
                    if "bvid" in data:
                        processed_bvs.add(data["bvid"])
                except json.JSONDecodeError:
                    continue
    return processed_bvs


def save_video_info(video_info, data_file: Path):
    """将视频元数据追加到指定的 JSONL 文件。"""
    with open(data_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(video_info, ensure_ascii=False) + "\n")


def deduplicate_jsonl(data_file: Path):
    """读取指定的 JSONL 文件，删除重复项并覆写。"""
    if not data_file.exists():
        logger.warning(f"数据文件不存在: {data_file}")
        return 0
    
    unique_videos = {}
    with open(data_file, "r", encoding="utf-8") as f:
        for line in f:
            try:
                data = json.loads(line)
                if "bvid" in data:
                    unique_videos[data["bvid"]] = data
            except json.JSONDecodeError:
                continue
    
    with open(data_file, "w", encoding="utf-8") as f:
        for video in unique_videos.values():
            f.write(json.dumps(video, ensure_ascii=False) + "\n")
    
    logger.info(f"去重完成，保留了 {len(unique_videos)} 个唯一视频。")
    return len(unique_videos)
