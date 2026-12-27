"""表格路由：上传、列表、详情、删除。"""

import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile

from table_agent.api.deps import AppContext
from table_agent.api.schemas.table import (
    ColumnSchema,
    TableDetailResponse,
    TableListResponse,
    TableSummary,
    TableUploadResponse,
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
    session_id: str | None = Form(default=None, description="关联的会话 ID"),
) -> TableUploadResponse:
    ctx = _ctx(request)
    config = ctx.config.tables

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
            tmp_path, session_id=session_id
        )
    finally:
        tmp_path.unlink(missing_ok=True)

    # 4. 构造响应
    schema = await ctx.table_service.get_schema(table_id)
    return TableUploadResponse(
        table_id=table_id,
        filename=filename,
        row_count=schema.row_count,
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
    request: Request, session_id: str | None = None
) -> TableListResponse:
    ctx = _ctx(request)
    ids = await ctx.table_service.list_tables(session_id=session_id)
    summaries: list[TableSummary] = []
    for tid in ids:
        schema = await ctx.table_service.get_schema(tid)
        summaries.append(
            TableSummary(
                table_id=tid,
                row_count=schema.row_count,
                column_count=len(schema.columns),
            )
        )
    return TableListResponse(tables=summaries, total=len(summaries))


@router.get("/{table_id}", response_model=TableDetailResponse, summary="表格详情")
async def get_table(request: Request, table_id: str) -> TableDetailResponse:
    ctx = _ctx(request)
    schema = await ctx.table_service.get_schema(table_id)   # 不存在 → 404
    return TableDetailResponse(
        table_id=table_id,
        row_count=schema.row_count,
        columns=[
            ColumnSchema(
                name=c.name, dtype=c.dtype,
                nullable=c.nullable, sample=c.sample,
            )
            for c in schema.columns
        ],
    )


@router.delete("/{table_id}", status_code=204, summary="删除表格")
async def delete_table(request: Request, table_id: str) -> None:
    ctx = _ctx(request)
    await ctx.table_service.delete_table(table_id)