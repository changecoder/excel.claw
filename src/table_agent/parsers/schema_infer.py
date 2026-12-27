import math
from typing import Any

import pandas as pd

from table_agent.models.table import Column, TableSchema


def _to_jsonable(value: Any) -> Any:
    """把 numpy / pandas 标量转为 Python 原生类型，保证 JSON 可序列化。"""
    if value is None:
        return None
    # NaN / NA
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    # numpy 标量
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except Exception:
            pass
    # Timestamp
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    # float nan/inf
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def infer_schema(
    df: pd.DataFrame, *, table_id: str, sample_rows: int = 5
) -> TableSchema:
    columns: list[Column] = []
    for col in df.columns:
        series = df[col]
        # 非空样本，避免样本全是 NaN
        non_null = series.dropna()
        sample = [_to_jsonable(v) for v in non_null.head(sample_rows).tolist()]
        columns.append(
            Column(
                name=str(col),
                dtype=str(series.dtype),
                nullable=bool(series.isna().any()),
                sample=sample,
            )
        )
    return TableSchema(table_id=table_id, columns=columns, row_count=int(len(df)))