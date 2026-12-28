"""Tools for workbook sheet management and Excel export."""

from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

from table_agent.core.exceptions import ToolExecutionError
from table_agent.services.table_service import TableService
from table_agent.tools.base import Tool


class WorkbookSheetArgs(BaseModel):
    table_id: str = Field(..., description="表格/工作簿 ID")
    action: Literal["list", "create", "delete"]
    sheet_name: str | None = Field(
        default=None, description="创建或删除时使用的工作表名称"
    )
    columns: list[str] | None = Field(
        default=None, description="新工作表的列名；创建时至少提供一列"
    )


class WorkbookSheetTool(Tool):
    name = "workbook_sheet"
    description = (
        "查看工作簿的工作表，或在用户明确要求时创建/删除工作表。"
        "新工作表需要提供列名；不能删除最后一个工作表。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "table_id": {"type": "string", "description": "表格/工作簿 ID"},
            "action": {
                "type": "string",
                "enum": ["list", "create", "delete"],
            },
            "sheet_name": {
                "type": "string",
                "description": "创建或删除时使用的工作表名称",
            },
            "columns": {
                "type": "array",
                "items": {"type": "string"},
                "description": "新工作表的列名，创建时至少提供一列",
            },
        },
        "required": ["table_id", "action"],
    }
    ArgsModel = WorkbookSheetArgs

    def __init__(self, table_service: TableService) -> None:
        self._tables = table_service

    async def execute(
        self,
        table_id: str,
        action: Literal["list", "create", "delete"],
        sheet_name: str | None = None,
        columns: list[str] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            names = await self._tables.get_sheets(
                table_id, session_id=session_id
            )
            details = []
            for name in names:
                schema = await self._tables.get_schema(
                    table_id, name, session_id=session_id
                )
                details.append(
                    {
                        "name": name,
                        "row_count": schema.row_count,
                        "columns": [
                            {"name": column.name, "dtype": column.dtype}
                            for column in schema.columns
                        ],
                    }
                )
            version, _ = await self._tables.list_versions(
                table_id, session_id=session_id
            )
            return {
                "table_id": table_id,
                "version": version,
                "sheets": details,
            }

        if not sheet_name:
            raise ToolExecutionError(
                "create/delete 操作必须提供 sheet_name",
                code="sheet_name_required",
            )
        if action == "create":
            if columns is None:
                raise ToolExecutionError(
                    "创建工作表时必须提供 columns",
                    code="sheet_columns_required",
                )
            version, schema = await self._tables.create_sheet(
                table_id,
                sheet_name,
                columns,
                session_id=session_id,
            )
            return {
                "table_id": table_id,
                "action": action,
                "sheet_name": sheet_name,
                "version": version,
                "row_count": schema.row_count,
                "columns": [column.name for column in schema.columns],
            }

        version = await self._tables.delete_sheet(
            table_id, sheet_name, session_id=session_id
        )
        return {
            "table_id": table_id,
            "action": action,
            "sheet_name": sheet_name,
            "version": version,
        }


class WorkbookExportArgs(BaseModel):
    table_id: str = Field(..., description="表格/工作簿 ID")


class WorkbookExportTool(Tool):
    name = "workbook_export"
    description = (
        "获取当前 Excel 工作簿的下载地址。每次修改后都会生成对应版本的 .xlsx 文件。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "table_id": {"type": "string", "description": "表格/工作簿 ID"}
        },
        "required": ["table_id"],
    }
    ArgsModel = WorkbookExportArgs

    def __init__(self, table_service: TableService) -> None:
        self._tables = table_service

    async def execute(
        self, table_id: str, session_id: str | None = None
    ) -> dict[str, str | int]:
        filename, _ = await self._tables.export_workbook(
            table_id, session_id=session_id
        )
        version, _ = await self._tables.list_versions(
            table_id, session_id=session_id
        )
        return {
            "table_id": table_id,
            "filename": filename,
            "version": version,
            "download_path": (
                f"/api/v1/tables/{table_id}/export"
                + (
                    f"?session_id={quote(session_id, safe='')}"
                    if session_id is not None
                    else ""
                )
            ),
        }
