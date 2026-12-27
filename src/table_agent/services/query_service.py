"""DuckDB 只读查询：把 DataFrame 注册为表，执行 SELECT，返回结果。"""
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

    async def run_sql(self, table_id: str, sql: str) -> QueryResult:
        """在指定表格上执行只读 SQL。表名即 table_id。"""
        df = await self._tables.get_dataframe(table_id)   # 不存在时抛 TableNotFoundError
        _validate_sql(sql)

        # DuckDB 操作是同步阻塞的；用独立内存连接，避免跨请求状态污染
        con = duckdb.connect(":memory:")
        try:
            con.register(table_id, df)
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