from contextlib import AsyncExitStack
from dataclasses import dataclass, field

from table_agent.agents.table_agent import TableAgent
from table_agent.core.config import AppConfig
from table_agent.core.logging import get_logger
from table_agent.llm.client import LLMClient
from table_agent.llm.prompt_loader import PromptLoader
from table_agent.services.query_service import QueryService
from table_agent.services.table_service import TableService
from table_agent.session.manager import SessionManager
from table_agent.tools.registry import ToolRegistry

logger = get_logger(__name__)

@dataclass
class AppContext:
    """挂在 app.state.ctx 上的依赖容器。"""
    config: AppConfig
    table_agent: TableAgent
    tools: ToolRegistry
    session_manager: SessionManager
    llm: LLMClient
    table_service: TableService
    query_service: QueryService
    # 保存清理回调，关闭时逆序执行；不参与外部访问
    _exit_stack: AsyncExitStack = field(repr=False, default_factory=AsyncExitStack)


async def init_context() -> AppContext:
    """按依赖顺序构造所有组件；失败时回滚已初始化部分后再抛出。"""
    stack = AsyncExitStack()
    try:
        # 1. 配置
        config = AppConfig()
        logger.info(
            "config loaded: llm=%s model=%s session_backend=%s prompt_system=%s",
            config.llm.provider,
            config.llm.model,
            config.session.backend,
            config.prompts.system,
        )
        # 2. LLM 客户端
        llm = LLMClient.from_config(config.llm)
        await llm.startup()
        stack.push_async_callback(llm.aclose)

        # 3. 会话存储（Redis / SQLite / 内存）
        session_manager = SessionManager.from_config(config.session)
        await session_manager.startup()
        stack.push_async_callback(session_manager.aclose)

        # 4. 表格服务（本地文件 / 对象存储）
        table_service = TableService(
            config.tables,
            s3_config=config.s3,
        )
        await table_service.startup()
        stack.push_async_callback(table_service.aclose)

        query_service = QueryService(table_service)

        # 5. 工具注册表（无外部资源，纯内存）
        tools = ToolRegistry()
        tools.register_defaults(
            config=config,
            table_service=table_service,
            query_service=query_service,
        )

        # 6. 主 Agent（依赖以上全部）
        prompt_loader = PromptLoader.from_config(config.prompts.dir)
        agent = TableAgent(
            llm=llm,
            tools=tools,
            session_manager=session_manager,
            config=config,
            system_prompt_name=config.prompts.system,
            prompt_loader=prompt_loader,
        )

        return AppContext(
            config=config,
            tools=tools,
            llm=llm,
            session_manager=session_manager,
            table_service=table_service,
            query_service=query_service,
            table_agent=agent,
            _exit_stack=stack,
        )
    except Exception:
        # 回滚：逆序关闭已成功的组件，屏蔽关闭阶段的二次异常，保留原始失败原因
        logger.error("init_context failed, rolling back", exc_info=True)
        try:
            await stack.aclose()
        except Exception:
            logger.warning("rollback error ignored", exc_info=True)
        raise

async def shutdown_context(ctx: AppContext) -> None:
    """优雅关闭"""
    try:
        await ctx._exit_stack.aclose()
    except Exception:
        # AsyncExitStack 已经逐项执行了回调；这里只兜底防止异常继续冒泡
        logger.warning("shutdown completed with errors", exc_info=True)
    else:
        logger.info("context closed cleanly")