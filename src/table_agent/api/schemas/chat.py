from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    session_id: str = Field(..., description="会话 ID，由 POST /sessions 创建")
    question: str = Field(..., min_length=1, description="自然语言问题")

class ChatResponse(BaseModel):
    session_id: str
    answer: str