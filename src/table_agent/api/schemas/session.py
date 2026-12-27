from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

class SessionCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200, description="会话标题")

class SessionResponse(BaseModel):
    id: str
    title: str | None = None
    created_at: datetime
    updated_at: datetime
    table_ids: list[str] = Field(default_factory=list, description="关联的表格 ID 列表")

class SessionListResponse(BaseModel):
    sessions: list[SessionResponse]
    total: int

class MessageItem(BaseModel):
    role: str
    content: str
    created_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)

class SessionDetailResponse(SessionResponse):
    messages: list[MessageItem] = Field(default_factory=list)