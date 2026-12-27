import logging
import os
import sys

def _build_handler() -> logging.Handler:
    stream = sys.stdout
    handler = logging.StreamHandler(stream)

    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    return handler

def setup_logging(level: str | None = None) -> None:
    """初始化根日志器。多次调用只生效一次（除显式调整级别）。"""
    level_name = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    level_no = getattr(logging, level_name, logging.INFO)

    root = logging.getLogger()
    root.setLevel(level_no)

    # 清掉可能由 uvicorn/库预先加上的 handler，避免日志重复输出
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(_build_handler())

    # 让 uvicorn 复用根 handler，避免它自带 handler 造成重复
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).propagate = True

def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)