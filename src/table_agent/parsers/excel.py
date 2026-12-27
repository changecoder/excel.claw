"""Excel 解析：仅支持 .xlsx（openpyxl 引擎）。.xls 需额外装 xlrd，未启用。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from table_agent.core.exceptions import TableLoadError


def parse_excel(path: Path) -> pd.DataFrame:
    try:
        # 只读第一个 sheet；多 sheet 支持是后续扩展点
        return pd.read_excel(path, engine="openpyxl", sheet_name=0)
    except ValueError as exc:
        raise TableLoadError(
            f"Excel 无可用工作表: {path}: {exc}", code="excel_empty"
        ) from exc
    except Exception as exc:
        raise TableLoadError(
            f"Excel 解析失败: {path}: {exc}", code="excel_parse_failed"
        ) from exc