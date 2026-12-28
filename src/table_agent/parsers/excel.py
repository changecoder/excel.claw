"""Excel 解析：仅支持 .xlsx（openpyxl 引擎）。.xls 需额外装 xlrd，未启用。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from table_agent.core.exceptions import TableLoadError


def parse_excel(path: Path) -> pd.DataFrame:
    sheets = parse_excel_sheets(path)
    return next(iter(sheets.values()))


def parse_excel_sheets(path: Path) -> dict[str, pd.DataFrame]:
    try:
        sheets = pd.read_excel(path, engine="openpyxl", sheet_name=None)
        if not sheets:
            raise TableLoadError(
                f"Excel 无可用工作表: {path}", code="excel_empty"
            )
        return sheets
    except TableLoadError:
        raise
    except ValueError as exc:
        raise TableLoadError(
            f"Excel 无可用工作表: {path}: {exc}", code="excel_empty"
        ) from exc
    except Exception as exc:
        raise TableLoadError(
            f"Excel 解析失败: {path}: {exc}", code="excel_parse_failed"
        ) from exc