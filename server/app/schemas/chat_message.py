from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: str = Field(..., description="角色: system/user/assistant")
    content: str = Field(..., description="消息内容")