"""DuckDB DML tool for explicit spreadsheet edits."""

from pydantic import BaseModel, Field

from table_agent.services.query_service import QueryService
from table_agent.tools.base import Tool


class SQLUpdateArgs(BaseModel):
    table_id: str = Field(..., description="表格/工作簿 ID")
    sheet_name: str | None = Field(
        default=None, description="目标工作表；省略时使用第一个工作表"
    )
    sql: str = Field(
        ...,
        min_length=1,
        description="针对 table_id 执行的单条 INSERT、UPDATE 或 DELETE",
    )


class SQLUpdateTool(Tool):
    name = "sql_update"
    description = (
        "仅在用户明确要求修改数据时调用。对指定工作表执行单条 DuckDB "
        "INSERT、UPDATE 或 DELETE，并将整个工作簿保存为新版本。"
        "表名使用传入的 table_id；执行前先调用 schema_tool 确认列名。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "table_id": {"type": "string", "description": "表格/工作簿 ID"},
            "sheet_name": {
                "type": "string",
                "description": "目标工作表；省略时使用第一个工作表",
            },
            "sql": {
                "type": "string",
                "description": "单条 INSERT、UPDATE 或 DELETE 语句",
            },
        },
        "required": ["table_id", "sql"],
    }
    ArgsModel = SQLUpdateArgs

    def __init__(self, query_service: QueryService) -> None:
        self._query = query_service

    async def execute(
        self,
        table_id: str,
        sql: str,
        sheet_name: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, int | str | None]:
        version, row_count = await self._query.run_update(
            table_id, sql, sheet_name, session_id=session_id
        )
        return {
            "table_id": table_id,
            "sheet_name": sheet_name,
            "version": version,
            "row_count": row_count,
        }
