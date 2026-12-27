from pathlib import Path

import pandas as pd

from table_agent.core.exceptions import TableLoadError

# 按优先级尝试；中文表格常见 utf-8-sig / gbk
_ENCODINGS = ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin1")


def parse_csv(path: Path) -> pd.DataFrame:
    last_error: Exception | None = None
    for enc in _ENCODINGS:
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except pd.errors.EmptyDataError as exc:
            raise TableLoadError(f"CSV 为空: {path}", code="csv_empty") from exc
        except pd.errors.ParserError as exc:
            raise TableLoadError(
                f"CSV 解析失败: {path}: {exc}", code="csv_parse_failed"
            ) from exc
    raise TableLoadError(
        f"无法确定 CSV 编码（尝试了 {_ENCODINGS}）: {last_error}",
        code="csv_encoding_failed",
    )