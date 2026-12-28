"""SQL 工具：在表格上执行只读查询。"""

from typing import Any

from pydantic import BaseModel, Field

from table_agent.services.query_service import QueryService
from table_agent.tools.base import Tool


class SQLArgs(BaseModel):
    table_id: str = Field(..., description="表格 ID")
    sheet_name: str | None = Field(
        default=None, description="工作表名称；省略时使用第一个工作表"
    )
    sql: str = Field(..., min_length=1, description="只读 SELECT 查询")


class SQLTool(Tool):
    name = "sql_query"
    description = (
        "在指定表格上执行只读 SQL 查询（DuckDB 语法）。"
        "表名使用传入的 table_id；sheet_name 指定工作表，省略则使用第一个工作表。"
        "只允许 SELECT / WITH 语句。"
        "结果超过 100 行会被截断。"
        "执行前建议先调用 schema_tool 确认列名。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "table_id": {"type": "string", "description": "表格 ID"},
            "sheet_name": {
                "type": "string",
                "description": "工作表名称；省略时使用第一个工作表",
            },
            "sql": {"type": "string", "description": "SELECT 查询语句"},
        },
        "required": ["table_id", "sql"],
    }
    ArgsModel = SQLArgs

    def __init__(self, query_service: QueryService) -> None:
        self._query = query_service

    async def execute(
        self,
        table_id: str,
        sql: str,
        sheet_name: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        result = await self._query.run_sql(
            table_id, sql, sheet_name, session_id=session_id
        )
        return {
            "table": result.df,            # TableAgent 会提取为 table 事件
            "row_count": result.row_count,
            "truncated": result.truncated,
        }