from typing import Dict, List, Optional

from app.schemas.chat_message import ChatMessage
from app.services.render_system_prompt import render_system_prompt


def build_initial_messages(
    user_query: str,
    history: Optional[List[ChatMessage]] = None,
) -> List[Dict[str, str]]:
    """
    组装 ReAct Agent 的初始 messages
    1. system: ReAct 格式约束 + 工具描述（渲染一次，带缓存）
    2. history: 历史对话（可选，按原 role 保留）
    3. user: 当前用户问题
    """
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": render_system_prompt()},
    ]

    if history:
        for msg in history:
            role = msg.role.value if hasattr(msg.role, "value") else msg.role
            if role == "system":
              continue
            messages.append({"role": role, "content": msg.content})

    messages.append({"role": "user", "content": user_query})

    return messages