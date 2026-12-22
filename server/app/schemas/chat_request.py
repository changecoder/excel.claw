from typing import List, Optional

from pydantic import BaseModel, Field

from app.schemas.chat_message import ChatMessage

class ChatRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="用户输入的提示词")
    system_prompt: Optional[str] = Field(
        default="你是一个乐于助人的AI助手。",
        description="系统提示词"
    )
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(default=None, ge=1)
    history: Optional[List[ChatMessage]] = Field(
        default=None, description="历史对话上下文"
    )