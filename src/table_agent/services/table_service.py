"""表格生命周期管理：上传解析、存储、schema、释放。"""

import asyncio
import uuid
from pathlib import Path

import pandas as pd

from table_agent.core.config import TablesConfig
from table_agent.core.exceptions import (
    TableLoadError,
    TableNotFoundError,
    TableUnsupportedTypeError,
    TableUploadTooLargeError,
)
from table_agent.core.logging import get_logger
from table_agent.models.table import TableSchema
from table_agent.parsers.csv import parse_csv
from table_agent.parsers.excel import parse_excel
from table_agent.parsers.normalizer import normalize
from table_agent.parsers.schema_infer import infer_schema

logger = get_logger(__name__)


def _new_table_id() -> str:
    """生成合法 SQL 标识符格式的 table_id（tbl_ + 8 位 hex）。"""
    return f"tbl_{uuid.uuid4().hex[:8]}"


class TableService:
    """持有 table_id → DataFrame / TableSchema 的映射，管理会话关联。"""

    supports_ping = False   # 本地存储无需探活

    def __init__(self, config: TablesConfig) -> None:
        self._config = config
        self._tables: dict[str, pd.DataFrame] = {}
        self._schemas: dict[str, TableSchema] = {}
        self._session_tables: dict[str, set[str]] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def startup(self) -> None:
        self._config.storage_dir.mkdir(parents=True, exist_ok=True)
        logger.info("table service ready: storage_dir=%s", self._config.storage_dir)

    async def aclose(self) -> None:
        self._tables.clear()
        self._schemas.clear()
        self._session_tables.clear()

    # ------------------------------------------------------------------
    # 入库
    # ------------------------------------------------------------------
    async def ingest_file(
        self, path: str | Path, *, session_id: str | None = None
    ) -> str:
        """解析文件 → 清洗 → 推断 schema → 存入内存 → 返回 table_id。"""
        path = Path(path)

        # 1. 扩展名与大小校验（路由层已校验，这里作为服务层兜底）
        ext = path.suffix.lower()
        if ext not in self._config.allowed_extensions:
            raise TableUnsupportedTypeError(
                f"不支持的扩展名: {ext}，允许: {self._config.allowed_extensions}"
            )
        size_mb = path.stat().st_size / (1024 * 1024)
        if size_mb > self._config.max_file_size_mb:
            raise TableUploadTooLargeError(
                f"文件过大: {size_mb:.1f}MB > {self._config.max_file_size_mb}MB"
            )

        # 2. 解析（pandas 读取是阻塞的，放线程池避免阻塞事件循环）
        if ext == ".csv":
            df = await asyncio.to_thread(parse_csv, path)
        elif ext == ".xlsx":
            df = await asyncio.to_thread(parse_excel, path)
        else:
            raise TableLoadError(f"没有可用解析器: {ext}")

        if df.empty:
            raise TableLoadError("表格为空（无数据行）", code="table_empty")

        # 3. 清洗 + schema 推断
        df = normalize(df)
        table_id = _new_table_id()
        schema = infer_schema(df, table_id=table_id)

        # 4. 存储
        self._tables[table_id] = df
        self._schemas[table_id] = schema
        if session_id:
            self._session_tables.setdefault(session_id, set()).add(table_id)

        logger.info(
            "ingested %s: %d 行 × %d 列 (session=%s)",
            table_id, len(df), len(df.columns), session_id,
        )
        return table_id

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    async def get_dataframe(self, table_id: str) -> pd.DataFrame:
        """返回共享的 DataFrame 引用。调用方不得原地修改。"""
        df = self._tables.get(table_id)
        if df is None:
            raise TableNotFoundError(f"表格不存在: {table_id}")
        return df

    async def get_schema(self, table_id: str) -> TableSchema:
        schema = self._schemas.get(table_id)
        if schema is None:
            raise TableNotFoundError(f"表格不存在: {table_id}")
        return schema

    async def list_tables(self, session_id: str | None = None) -> list[str]:
        if session_id is None:
            return list(self._tables.keys())
        return sorted(self._session_tables.get(session_id, set()))

    # ------------------------------------------------------------------
    # 释放
    # ------------------------------------------------------------------
    async def delete_table(self, table_id: str) -> None:
        if table_id not in self._tables:
            raise TableNotFoundError(f"表格不存在: {table_id}")
        self._tables.pop(table_id)
        self._schemas.pop(table_id)
        for tables in self._session_tables.values():
            tables.discard(table_id)

    async def release_session(self, session_id: str) -> None:
        """会话删除时级联释放其关联表格。"""
        table_ids = self._session_tables.pop(session_id, set())
        for tid in table_ids:
            self._tables.pop(tid, None)
            self._schemas.pop(tid, None)
        if table_ids:
            logger.info("released %d tables for session %s", len(table_ids), session_id)