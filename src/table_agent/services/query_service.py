"""通过 DuckDB 查询已持久化的 Parquet 表格。"""
import re
from dataclasses import dataclass

import duckdb
import pandas as pd

from table_agent.core.exceptions import ToolExecutionError
from table_agent.core.logging import get_logger
from table_agent.services.table_service import TableService

logger = get_logger(__name__)

# 只允许 SELECT / WITH 开头；拒绝其他语句类型
_SELECT_START = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)

# 危险关键字（即使出现在子查询里也拒绝）；字符串常量可能误伤，可接受
_DANGEROUS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|"
    r"ATTACH|DETACH|PRAGMA|COPY|EXPORT|IMPORT|INSTALL|LOAD|CALL)\b",
    re.IGNORECASE,
)


@dataclass
class QueryResult:
    df: pd.DataFrame
    row_count: int
    truncated: bool


def _validate_sql(sql: str) -> None:
    s = sql.strip()
    if not s:
        raise ToolExecutionError("SQL 为空", code="sql_empty")
    if not _SELECT_START.match(s):
        raise ToolExecutionError(
            "只允许 SELECT / WITH 查询", code="sql_not_select"
        )
    # 拒绝多语句：按分号切分，超过一条非空语句即拒绝
    # （分号出现在字符串常量里会误判，但 LLM 生成的 SQL 极少含此情况）
    parts = [p for p in s.split(";") if p.strip()]
    if len(parts) > 1:
        raise ToolExecutionError(
            "不允许多条语句", code="sql_multiple_statements"
        )
    if _DANGEROUS.search(s):
        raise ToolExecutionError(
            "SQL 包含不允许的关键字", code="sql_dangerous_keyword"
        )


class QueryService:
    def __init__(self, table_service: TableService, *, max_rows: int = 100) -> None:
        self._tables = table_service
        self._max_rows = max_rows

    async def run_sql(
        self,
        table_id: str,
        sql: str,
        sheet_name: str | None = None,
        *,
        session_id: str | None = None,
    ) -> QueryResult:
        """在指定表格工作表上执行只读 SQL。表名即 table_id。"""
        df = await self._tables.get_dataframe(
            table_id, sheet_name=sheet_name, session_id=session_id
        )
        _validate_sql(sql)

        # 仅把当前表加载进内存查询，避免用户 SQL 访问其他本地文件。
        con = duckdb.connect(
            ":memory:", config={"enable_external_access": "false"}
        )
        try:
            con.register("incoming_data", df)
            con.execute(
                f'CREATE TABLE "{table_id}" AS SELECT * FROM incoming_data'
            )
            result_df = con.execute(sql).df()
        except duckdb.Error as exc:
            # 把 DuckDB 错误原文交给 LLM，便于它修正 SQL
            raise ToolExecutionError(
                f"SQL 执行失败: {exc}", code="sql_execution_failed"
            ) from exc
        finally:
            con.close()

        truncated = False
        if len(result_df) > self._max_rows:
            result_df = result_df.head(self._max_rows).reset_index(drop=True)
            truncated = True

        return QueryResult(
            df=result_df, row_count=len(result_df), truncated=truncated
        )

    async def run_update(
        self,
        table_id: str,
        sql: str,
        sheet_name: str | None = None,
        *,
        session_id: str | None = None,
    ) -> tuple[int, int]:
        """执行可持久化的 DuckDB DML，返回工作簿版本和行数。"""
        version, schema = await self._tables.update_sql(
            table_id,
            sql,
            sheet_name=sheet_name,
            session_id=session_id,
        )
        return version, schema.row_count