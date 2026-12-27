"""表格清洗：列名规整、空行列清理、重复列名重命名。"""
from __future__ import annotations

import pandas as pd


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """返回清洗后的 DataFrame，不修改入参。"""
    df = df.copy()

    # 1. 列名统一为 str 并去首尾空白；空列名补占位
    df.columns = [
        str(c).strip() or f"col_{i}" for i, c in enumerate(df.columns)
    ]

    # 2. 重复列名加后缀（pandas 读取时会自动加 .1，但构造数据可能不经过）
    seen: dict[str, int] = {}
    new_cols: list[str] = []
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            new_cols.append(f"{c}_{seen[c]}")
        else:
            seen[c] = 0
            new_cols.append(c)
    df.columns = new_cols

    # 3. 去掉全空行、全空列
    df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)

    return df