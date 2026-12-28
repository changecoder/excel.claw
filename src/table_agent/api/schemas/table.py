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
    sheet_names: list[str] = Field(default_factory=list)


class TableSummary(BaseModel):
    table_id: str
    row_count: int
    column_count: int
    sheet_names: list[str] = Field(default_factory=list)


class TableListResponse(BaseModel):
    tables: list[TableSummary]
    total: int


class TableDetailResponse(BaseModel):
    table_id: str
    row_count: int
    columns: list[ColumnSchema]
    sheet_names: list[str] = Field(default_factory=list)


class TableUpdateRequest(BaseModel):
    sql: str = Field(..., min_length=1, description="针对该表的单条 INSERT、UPDATE 或 DELETE")
    sheet_name: str | None = Field(
        default=None, description="工作表名称；省略时使用第一个工作表"
    )


class TableUpdateResponse(BaseModel):
    table_id: str
    version: int
    row_count: int


class TableVersionsResponse(BaseModel):
    table_id: str
    current_version: int
    previous_versions: list[int]


class TableSheetCreateRequest(BaseModel):
    sheet_name: str = Field(..., min_length=1, max_length=31)
    columns: list[str] = Field(..., min_length=1)


class TableSheetListResponse(BaseModel):
    table_id: str
    current_version: int
    sheets: list[dict[str, Any]]


class TableSheetResponse(BaseModel):
    table_id: str
    sheet_name: str
    version: int
    row_count: int | None = None
    columns: list[str] = Field(default_factory=list)