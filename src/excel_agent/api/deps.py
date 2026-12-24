from contextlib import AsyncExitStack
from dataclasses import dataclass, field

from excel_agent.agents.excel_agent import ExcelAgent
from excel_agent.core.config import AppConfig, load_config
from excel_agent.core.logging import get_logger
from excel_agent.session.manager import SessionManager
from excel_agent.tools.registry import ToolRegistry

logger = get_logger(__name__)

@dataclass
class AppContext:
    """挂在 app.state.ctx 上的依赖容器。"""
    config: AppConfig
    excel_agent: ExcelAgent
    tools: ToolRegistry
    session_manager: SessionManager
    # 保存清理回调，关闭时逆序执行；不参与外部访问
    _exit_stack: AsyncExitStack = field(repr=False, default_factory=AsyncExitStack)


async def init_context(config_path: str | None = None) -> AppContext:
    """按依赖顺序构造所有组件；失败时回滚已初始化部分后再抛出。"""
    stack = AsyncExitStack()
    try:
        # 1. 配置
        config = load_config(config_path)

        # 2. LLM

        # 3. 工具注册表（无外部资源，纯内存）
        tools = ToolRegistry()

        # 4. 会话存储（Redis / SQLite / 内存）
        session_manager = SessionManager.from_config(config.session)
        stack.push_async_callback(session_manager.aclose)

        # 5. 表格服务（本地文件 / 对象存储）

        # 6. 主 Agent（依赖以上全部）
        agent = ExcelAgent()

        return AppContext(
            config=config,
            tools=tools,
            session_manager=session_manager,
            excel_agent=agent,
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