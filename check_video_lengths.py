import os
import subprocess
import json
import sys
import argparse
import csv
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
import threading

def get_video_duration(file_path):
    """获取视频文件的时长（秒）"""
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', file_path],
            capture_output=True, text=True, timeout=30
        )
        data = json.loads(result.stdout)
        duration = float(data['format']['duration'])
        return duration
    except Exception as e:
        print(f"\nError getting duration for {file_path}: {e}", file=sys.stderr)
        return None

def load_existing_results(output_file):
    """从CSV文件加载已处理的BVID集合"""
    processed_bvids = {}
    if os.path.exists(output_file):
        try:
            with open(output_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    processed_bvids[row['BVID']] = float(row['Duration(seconds)'])
            print(f"已加载 {len(processed_bvids)} 个已处理的视频记录")
        except Exception as e:
            print(f"读取已有结果文件时出错: {e}", file=sys.stderr)
    return processed_bvids

def scan_video_files(root_dir, processed_bvids):
    """扫描目录中的视频文件，返回未处理的文件列表"""
    video_extensions = {'.mp4', '.avi', '.mov', '.mkv', '.flv', '.wmv'}
    video_files = []
    scanned_bvids = set()  # 用于跟踪本次扫描中已发现的BVID
    
    for root, dirs, files in os.walk(root_dir):
        for file in files:
            file_lower = file.lower()
            if any(file_lower.endswith(ext) for ext in video_extensions):
                # 提取BVID（文件名不含扩展名）
                bvid = Path(file).stem
                
                # 跳过已在CSV中存在的文件
                if bvid in processed_bvids:
                    continue
                
                # 跳过在本次扫描中已经遇到的重复BVID
                if bvid in scanned_bvids:
                    continue
                
                scanned_bvids.add(bvid)
                file_path = os.path.join(root, file)
                video_files.append((file_path, bvid))
    
    return video_files

def process_video_file(video_info):
    """处理单个视频文件，返回(BVID, duration)元组"""
    file_path, bvid = video_info
    duration = get_video_duration(file_path)
    
    if duration is not None:
        return (bvid, duration)
    else:
        return None

class CSVWriter:
    """线程安全的CSV写入器"""
    def __init__(self, output_file, append=False):
        self.output_file = output_file
        self.lock = threading.Lock()
        self.file_exists = os.path.exists(output_file) and append
        
        # 如果是新文件，先写入表头
        if not self.file_exists:
            with open(output_file, 'w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['BVID', 'Duration(seconds)'])
    
    def write_result(self, bvid, duration):
        """线程安全地写入单条结果"""
        with self.lock:
            try:
                with open(self.output_file, 'a', encoding='utf-8', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow([bvid, duration])
                return True
            except Exception as e:
                print(f"\n写入CSV时出错: {e}", file=sys.stderr)
                return False

def main():
    parser = argparse.ArgumentParser(
        description='统计目录及子目录中视频文件的时长',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
示例:
  uv run check_video_lengths.py --dir ./videos --output results.csv
  uv run check_video_lengths.py --dir ./videos --output results.csv --workers 8
        '''
    )
    
    parser.add_argument('--dir', required=True, help='要扫描的视频目录路径')
    parser.add_argument('--output', required=True, help='输出CSV文件路径')
    parser.add_argument('--workers', type=int, default=4, help='并行处理的线程数（默认: 4）')
    
    args = parser.parse_args()
    
    # 验证目录是否存在
    if not os.path.isdir(args.dir):
        print(f"错误: 目录不存在: {args.dir}", file=sys.stderr)
        sys.exit(1)
    
    # 验证workers参数
    if args.workers < 1:
        print(f"错误: workers必须大于0", file=sys.stderr)
        sys.exit(1)
    
    print(f"开始扫描目录: {args.dir}")
    print(f"并行线程数: {args.workers}")
    print(f"输出文件: {args.output}")
    print("-" * 60)
    
    # 加载已处理的结果
    processed_bvids = load_existing_results(args.output)
    
    # 扫描视频文件
    video_files = scan_video_files(args.dir, processed_bvids)
    
    if not video_files:
        print("没有发现需要处理的新视频文件")
        return
    
    print(f"发现 {len(video_files)} 个待处理的视频文件")
    print("-" * 60)
    
    # 初始化CSV写入器
    append_mode = len(processed_bvids) > 0
    csv_writer = CSVWriter(args.output, append=append_mode)
    
    # 统计成功和失败数量
    success_count = 0
    failed_count = 0
    
    # 使用线程池并行处理，并显示进度条
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        # 提交所有任务
        future_to_video = {executor.submit(process_video_file, video): video for video in video_files}
        
        # 使用tqdm显示进度
        with tqdm(total=len(video_files)) as pbar:
            for future in as_completed(future_to_video):
                result = future.result()
                if result is not None:
                    bvid, duration = result
                    # 立即写入CSV
                    if csv_writer.write_result(bvid, duration):
                        success_count += 1
                        pbar.set_postfix({"failed": failed_count})
                    else:
                        failed_count += 1
                        pbar.set_postfix({"failed": failed_count})
                else:
                    failed_count += 1
                    pbar.set_postfix({"failed": failed_count})
                
                pbar.update(1)
    
    print("-" * 60)
    print(f"处理完成: 成功 {success_count} 个，失败 {failed_count} 个")
    print(f"结果已保存到: {args.output}")
    print("任务完成！")

if __name__ == "__main__":
    main()
