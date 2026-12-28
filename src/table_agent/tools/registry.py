from typing import Any

from pydantic import ValidationError

from table_agent.core.config import AppConfig
from table_agent.core.exceptions import TableAgentError, ToolExecutionError
from table_agent.core.logging import get_logger
from table_agent.tools.base import Tool

logger = get_logger(__name__)

class ToolRegistry:
    """工具注册表。"""
    def __init__(self):
        self._tools = {}

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def register(self, tool: Tool) -> None:
        """注册单个工具实例。同名覆盖并告警（避免热重载时重复注册报错）。"""
        if tool.name in self._tools:
            logger.warning("tool %s already registered, overwriting", tool.name)
        self._tools[tool.name] = tool

    def register_defaults(
        self,
        *,
        config: AppConfig,
        table_service: Any,
        query_service: Any,
    ) -> None:
        """注册内置工具。依赖通过参数注入，registry 不自己构造服务。"""
        from table_agent.tools.schema_tool import SchemaTool
        from table_agent.tools.sql_tool import SQLTool
        from table_agent.tools.sql_update_tool import SQLUpdateTool
        from table_agent.tools.workbook_tool import (
            WorkbookExportTool,
            WorkbookSheetTool,
        )

        self.register(SchemaTool(table_service))
        self.register(SQLTool(query_service))
        self.register(SQLUpdateTool(query_service))
        self.register(WorkbookSheetTool(table_service))
        self.register(WorkbookExportTool(table_service))
        logger.info("register_defaults: %d tools available", len(self._tools))

    # ------------------------------------------------------------------
    # schema 导出（LLM 调用入口）
    # ------------------------------------------------------------------
    def schemas(self) -> list[dict[str, Any]]:
        """返回 OpenAI function calling 格式的工具列表。

        TableAgent 在每次 ReAct 迭代时调用此方法；返回空列表表示无工具可用，
        调用方应把空列表视为"不传 tools"（见 TableAgent 的 tool_schemas 处理）。
        """
        return [tool.to_openai_schema() for tool in self._tools.values()]

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    async def execute(
        self,
        name: str,
        args: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> Any:
        """按名执行工具。参数先经 ArgsModel 校验（若定义）。"""
        tool = self._tools.get(name)
        if tool is None:
            raise ToolExecutionError(
                f"unknown tool: {name}", code="tool_not_found"
            )

        # 参数校验
        validated: dict[str, Any] = args
        if tool.ArgsModel is not None:
            try:
                model = tool.ArgsModel(**args)
                validated = model.model_dump()
            except ValidationError as exc:
                details = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                           for e in exc.errors()]
                raise ToolExecutionError(
                    f"invalid arguments for tool {name}: {'; '.join(details)}",
                    code="tool_invalid_arguments",
                    details=details,
                ) from exc

        try:
            if session_id is None:
                return await tool.execute(**validated)
            return await tool.execute(
                **validated, session_id=session_id
            )
        except TableAgentError:
            raise
        except Exception as exc:
            logger.warning("tool %s raised: %s", name, exc, exc_info=True)
            raise ToolExecutionError(
                f"tool {name} failed: {exc}", code="tool_runtime_error"
            ) from exc
        
    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def names(self) -> list[str]:
        return list(self._tools.keys())

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def __len__(self) -> int:
        return len(self._tools)