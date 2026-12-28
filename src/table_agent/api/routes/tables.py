"""表格路由：上传、列表、详情、删除。"""

import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse

from table_agent.api.deps import AppContext
from table_agent.api.schemas.table import (
    ColumnSchema,
    TableDetailResponse,
    TableListResponse,
    TableSummary,
    TableUploadResponse,
    TableUpdateRequest,
    TableUpdateResponse,
    TableVersionsResponse,
    TableSheetCreateRequest,
    TableSheetListResponse,
    TableSheetResponse,
)
from table_agent.core.exceptions import (
    TableUnsupportedTypeError,
    TableUploadTooLargeError,
)
from table_agent.core.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/tables", tags=["tables"])


def _ctx(request: Request) -> AppContext:
    return request.app.state.ctx


@router.post(
    "",
    response_model=TableUploadResponse,
    status_code=201,
    summary="上传表格",
)
async def upload_table(
    request: Request,
    file: UploadFile = File(..., description=".csv 或 .xlsx 文件"),
    session_id: str = Form(..., min_length=1, description="关联的会话 ID"),
) -> TableUploadResponse:
    ctx = _ctx(request)
    config = ctx.config.tables
    await ctx.session_manager.ensure_exists(session_id)

    # 1. 扩展名校验
    filename = file.filename or "upload"
    ext = Path(filename).suffix.lower()
    if ext not in config.allowed_extensions:
        raise TableUnsupportedTypeError(
            f"不支持的扩展名: {ext}，允许: {config.allowed_extensions}"
        )

    # 2. 读取并校验大小（读进内存前先限制 chunk，避免大文件撑爆内存）
    max_bytes = config.max_file_size_mb * 1024 * 1024
    content = await file.read()
    if len(content) > max_bytes:
        raise TableUploadTooLargeError(
            f"文件过大: {len(content) / 1024 / 1024:.1f}MB > {config.max_file_size_mb}MB"
        )
    if not content:
        raise TableUnsupportedTypeError("上传的文件为空")

    # 3. 写入临时文件 → 解析 → 删除临时文件
    config.storage_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = config.storage_dir / f"upload_{uuid.uuid4().hex}{ext}"
    tmp_path.write_bytes(content)
    try:
        table_id = await ctx.table_service.ingest_file(
            tmp_path, session_id=session_id, filename=filename
        )
    finally:
        tmp_path.unlink(missing_ok=True)

    # 4. 构造响应
    schema = await ctx.table_service.get_schema(
        table_id, session_id=session_id
    )
    return TableUploadResponse(
        table_id=table_id,
        filename=filename,
        row_count=schema.row_count,
        sheet_names=await ctx.table_service.get_sheets(
            table_id, session_id=session_id
        ),
        columns=[
            ColumnSchema(
                name=c.name, dtype=c.dtype,
                nullable=c.nullable, sample=c.sample,
            )
            for c in schema.columns
        ],
    )


@router.get("", response_model=TableListResponse, summary="列出表格")
async def list_tables(
    request: Request, session_id: str
) -> TableListResponse:
    ctx = _ctx(request)
    ids = await ctx.table_service.list_tables(session_id=session_id)
    summaries: list[TableSummary] = []
    for tid in ids:
        schema = await ctx.table_service.get_schema(tid, session_id=session_id)
        summaries.append(
            TableSummary(
                table_id=tid,
                row_count=schema.row_count,
                sheet_names=await ctx.table_service.get_sheets(
                    tid, session_id=session_id
                ),
                column_count=len(schema.columns),
            )
        )
    return TableListResponse(tables=summaries, total=len(summaries))


@router.get("/{table_id}", response_model=TableDetailResponse, summary="表格详情")
async def get_table(
    request: Request, table_id: str, session_id: str
) -> TableDetailResponse:
    ctx = _ctx(request)
    schema = await ctx.table_service.get_schema(
        table_id, session_id=session_id
    )
    return TableDetailResponse(
        table_id=table_id,
        row_count=schema.row_count,
        sheet_names=await ctx.table_service.get_sheets(
            table_id, session_id=session_id
        ),
        columns=[
            ColumnSchema(
                name=c.name, dtype=c.dtype,
                nullable=c.nullable, sample=c.sample,
            )
            for c in schema.columns
        ],
    )


@router.patch(
    "/{table_id}",
    response_model=TableUpdateResponse,
    summary="执行表格更新",
)
async def update_table(
    request: Request,
    table_id: str,
    payload: TableUpdateRequest,
    session_id: str,
) -> TableUpdateResponse:
    ctx = _ctx(request)
    version, row_count = await ctx.query_service.run_update(
        table_id,
        payload.sql,
        payload.sheet_name,
        session_id=session_id,
    )
    return TableUpdateResponse(
        table_id=table_id,
        version=version,
        row_count=row_count,
    )


@router.get(
    "/{table_id}/sheets",
    response_model=TableSheetListResponse,
    summary="列出工作簿工作表",
)
async def list_sheets(
    request: Request, table_id: str, session_id: str
) -> TableSheetListResponse:
    ctx = _ctx(request)
    names = await ctx.table_service.get_sheets(
        table_id, session_id=session_id
    )
    version, _ = await ctx.table_service.list_versions(
        table_id, session_id=session_id
    )
    sheets = []
    for name in names:
        schema = await ctx.table_service.get_schema(
            table_id, name, session_id=session_id
        )
        sheets.append(
            {
                "name": name,
                "row_count": schema.row_count,
                "columns": [
                    {
                        "name": column.name,
                        "dtype": column.dtype,
                        "nullable": column.nullable,
                        "sample": column.sample,
                    }
                    for column in schema.columns
                ],
            }
        )
    return TableSheetListResponse(
        table_id=table_id,
        current_version=version,
        sheets=sheets,
    )


@router.post(
    "/{table_id}/sheets",
    response_model=TableSheetResponse,
    status_code=201,
    summary="创建工作表",
)
async def create_sheet(
    request: Request,
    table_id: str,
    payload: TableSheetCreateRequest,
    session_id: str,
) -> TableSheetResponse:
    version, schema = await _ctx(request).table_service.create_sheet(
        table_id,
        payload.sheet_name,
        payload.columns,
        session_id=session_id,
    )
    return TableSheetResponse(
        table_id=table_id,
        sheet_name=payload.sheet_name,
        version=version,
        row_count=schema.row_count,
        columns=[column.name for column in schema.columns],
    )


@router.delete(
    "/{table_id}/sheets/{sheet_name}",
    response_model=TableSheetResponse,
    summary="删除工作表",
)
async def delete_sheet(
    request: Request, table_id: str, sheet_name: str, session_id: str
) -> TableSheetResponse:
    version = await _ctx(request).table_service.delete_sheet(
        table_id, sheet_name, session_id=session_id
    )
    return TableSheetResponse(
        table_id=table_id,
        sheet_name=sheet_name,
        version=version,
    )


@router.get(
    "/{table_id}/export",
    response_class=StreamingResponse,
    summary="下载当前 Excel 工作簿",
)
async def export_workbook(
    request: Request, table_id: str, session_id: str
) -> StreamingResponse:
    filename, content = await _ctx(request).table_service.export_workbook(
        table_id, session_id=session_id
    )
    encoded_filename = quote(filename, safe="")
    return StreamingResponse(
        BytesIO(content),
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{encoded_filename}"
            )
        },
    )


@router.get(
    "/{table_id}/versions",
    response_model=TableVersionsResponse,
    summary="查看表格版本",
)
async def list_table_versions(
    request: Request, table_id: str, session_id: str
) -> TableVersionsResponse:
    current_version, previous_versions = await _ctx(
        request
    ).table_service.list_versions(table_id, session_id=session_id)
    return TableVersionsResponse(
        table_id=table_id,
        current_version=current_version,
        previous_versions=previous_versions,
    )


@router.delete("/{table_id}", status_code=204, summary="删除表格")
async def delete_table(
    request: Request, table_id: str, session_id: str
) -> None:
    ctx = _ctx(request)
    await ctx.table_service.delete_table(
        table_id, session_id=session_id
    )