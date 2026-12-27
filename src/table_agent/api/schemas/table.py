"""表格接口的请求/响应模型。"""

from typing import Any

from pydantic import BaseModel, Field


class ColumnSchema(BaseModel):
    name: str
    dtype: str
    nullable: bool
    sample: list[Any] = Field(default_factory=list)


class TableUploadResponse(BaseModel):
    table_id: str
    filename: str
    row_count: int
    columns: list[ColumnSchema]


class TableSummary(BaseModel):
    table_id: str
    row_count: int
    column_count: int


class TableListResponse(BaseModel):
    tables: list[TableSummary]
    total: int


class TableDetailResponse(BaseModel):
    table_id: str
    row_count: int
    columns: list[ColumnSchema]