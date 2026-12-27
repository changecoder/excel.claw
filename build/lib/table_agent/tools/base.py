from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel


class Tool(ABC):
    """工具抽象基类。

    子类需要：
    - 定义 `name`（唯一，小写下划线，如 "schema_tool"）
    - 定义 `description`（给 LLM 看，说明何时用、参数含义）
    - 定义 `parameters`（JSON Schema，dict 形式，描述入参）
    - 实现 `execute(**kwargs)`，返回可 JSON 序列化的结果

    可选覆盖 `ArgsModel`（Pydantic 模型）用于参数校验；
    不覆盖时 execute 直接收 **kwargs。
    """

    name: str
    description: str
    parameters: dict[str, Any]

    # 可选：子类定义一个 Pydantic 模型做参数校验
    ArgsModel: type[BaseModel] | None = None

    @abstractmethod
    async def execute(self, **kwargs: Any) -> Any:
        """执行工具。返回结果会被 json.dumps（default=str）序列化后喂回 LLM。"""

    # ------------------------------------------------------------------
    # OpenAI function calling schema 转换
    # ------------------------------------------------------------------
    def to_openai_schema(self) -> dict[str, Any]:
        """转为 OpenAI tools 数组中的一项。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def __repr__(self) -> str:
        return f"<Tool {self.name}>"