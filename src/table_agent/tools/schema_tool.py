"""Schema 工具：查询指定表格结构，或列出所有表格。"""

from typing import Any

from pydantic import BaseModel, Field

from table_agent.services.table_service import TableService
from table_agent.tools.base import Tool


class SchemaArgs(BaseModel):
    table_id: str | None = Field(
        default=None, description="表格 ID；留空则列出当前所有可用表格"
    )
    sheet_name: str | None = Field(
        default=None, description="工作表名称；省略时返回第一个工作表"
    )
    sample_rows: int = Field(default=5, ge=0, le=50, description="样本行数")


class SchemaTool(Tool):
    name = "schema_tool"
    description = (
        "查询表格结构：列名、数据类型、行数、样本值。"
        "不确定列名时先调用本工具，不要假设列名。"
        "不传 table_id 时列出所有可用表格。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "table_id": {
                "type": "string",
                "description": "表格 ID；省略则列出所有表格",
            },
            "sheet_name": {
                "type": "string",
                "description": "工作表名称；省略时返回第一个工作表",
            },
            "sample_rows": {
                "type": "integer",
                "description": "返回的样本值数量，默认 5",
                "default": 5,
            },
        },
        "required": [],
    }
    ArgsModel = SchemaArgs

    def __init__(self, table_service: TableService) -> None:
        self._tables = table_service

    async def execute(
        self,
        table_id: str | None = None,
        sample_rows: int = 5,
        sheet_name: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        # 列出模式
        if table_id is None:
            ids = await self._tables.list_tables(session_id=session_id)
            summaries = []
            for tid in ids:
                schema = await self._tables.get_schema(
                    tid, session_id=session_id
                )
                summaries.append(
                    {"table_id": tid, "row_count": schema.row_count,
                     "sheets": await self._tables.get_sheets(
                         tid, session_id=session_id
                     ),
                     "columns": [c.name for c in schema.columns]}
                )
            return {"tables": summaries, "count": len(summaries)}

        # 查结构模式
        schema = await self._tables.get_schema(
            table_id, sheet_name, session_id=session_id
        )
        # 按请求的 sample_rows 重取样本（schema 里存的是默认样本数）
        df = await self._tables.get_dataframe(
            table_id, sheet_name, session_id=session_id
        )
        columns = []
        for col in schema.columns:
            s = df[col.name].dropna()
            from table_agent.parsers.schema_infer import _to_jsonable
            sample = [
                _to_jsonable(v) for v in s.head(sample_rows).tolist()
            ]
            columns.append(
                {"name": col.name, "dtype": col.dtype,
                 "nullable": col.nullable, "sample": sample}
            )
        return {
            "table_id": table_id,
            "sheet_name": sheet_name or (
                await self._tables.get_sheets(
                    table_id, session_id=session_id
                )
            )[0],
            "row_count": schema.row_count,
            "sheets": await self._tables.get_sheets(
                table_id, session_id=session_id
            ),
            "columns": columns,
        }