import logging
import os

def setup_logging(level: str | None = None) -> None:
    """初始化根日志器。多次调用只生效一次（除显式调整级别）。"""
    level_name = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    level_no = getattr(logging, level_name, logging.INFO)

    root = logging.getLogger()
    root.setLevel(level_no)

def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)