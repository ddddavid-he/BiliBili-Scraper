"""统一日志配置模块"""
import logging
import sys
from typing import Optional


# 全局日志器注册表
_loggers = {}


# ANSI 颜色代码
class Colors:
    GREEN = '\033[92m'    # INFO - 绿色
    YELLOW = '\033[93m'   # WARNING - 黄色
    RED = '\033[91m'      # ERROR - 红色
    BLUE = '\033[94m'      
    PURPLE = '\033[95m'      
    CYAN = '\033[96m'      
    RESET = '\033[0m'     # 重置颜色


class ColoredFormatter(logging.Formatter):
    """支持彩色输出的 Formatter，仅对 [LEVEL] 块着色"""
    
    # 日志级别到颜色的映射
    COLORS_MAP = {
        logging.DEBUG: Colors.PURPLE,
        logging.INFO: Colors.GREEN,
        logging.WARNING: Colors.YELLOW,
        logging.ERROR: Colors.RED,
        logging.CRITICAL: Colors.RED,
    }
    
    def format(self, record: logging.LogRecord) -> str:
        """格式化日志记录"""
        # 获取日志级别对应的颜色
        color = self.COLORS_MAP.get(record.levelno, Colors.RESET)
        
        # 构建日志级别标识（带颜色）
        level_name = record.levelname
        colored_level = f"{color}[{level_name}]{Colors.RESET}"
        
        # 构建时间戳 (HH:MM:SS)
        timestamp = self.formatTime(record, "%H:%M:%S")
        
        # 构建模块名
        module_name = record.name
        
        # 构建最终日志信息
        message = record.getMessage()
        log_output = f"{colored_level} {timestamp} [{module_name}] {message}"
        
        # 处理异常信息
        if record.exc_info:
            log_output += "\n" + self.formatException(record.exc_info)
        
        return log_output


def get_logger(module_name: str, level: int = logging.INFO) -> logging.Logger:
    """
    获取配置好的日志器
    
    参数:
        module_name: 模块名称（通常为 __name__）
        level: 日志级别（默认 INFO）
    
    返回:
        配置好的 Logger 实例
    """
    logger = logging.getLogger(module_name)
    
    # 如果已配置过就直接返回
    if logger.handlers:
        return logger
    
    logger.setLevel(level)
    
    # 创建控制台处理器
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    
    # 设置彩色格式化器
    formatter = ColoredFormatter()
    console_handler.setFormatter(formatter)
    
    # 添加处理器到日志器
    logger.addHandler(console_handler)
    
    # 防止日志向上传播
    logger.propagate = False
    
    # 注册日志器到全局注册表
    _loggers[module_name] = logger
    
    return logger


def set_global_log_level(level: int) -> None:
    """
    设置所有已注册日志器的全局日志级别
    
    参数:
        level: 日志级别（例如 logging.DEBUG、logging.INFO）
    """
    for logger in _loggers.values():
        logger.setLevel(level)
        # 同时更新所有处理器的级别
        for handler in logger.handlers:
            handler.setLevel(level)
