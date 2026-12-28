
from table_agent.core.config import SessionConfig
from table_agent.core.exceptions import ConfigError
from table_agent.core.logging import get_logger
from table_agent.session.base import Message, Session, SessionStore
from table_agent.session.memory import MemoryStore
from table_agent.session.sqlite import SQLiteStore


logger = get_logger(__name__)

class SessionManager:
    """对上层暴露统一接口，内部持有一个 SessionStore 实现。"""

    def __init__(self, store: SessionStore) -> None:
        self._store = store

    async def create_session(self, *, title: str | None = None) -> Session:
        return await self._store.create_session(title=title)
    
    @classmethod
    def from_config(cls, config: SessionConfig) -> "SessionManager":
        backend = config.backend
        if backend == "memory":
            return cls(MemoryStore())
        if backend == "sqlite":
            return cls(SQLiteStore(config.sqlite_path))
        
        raise ConfigError(f"unsupported session backend: {backend}",
                          code="config_invalid_session_backend")

    # --- 生命周期 ---
    async def startup(self) -> None:
        await self._store.startup()
        logger.info("session manager started: backend=%s", type(self._store).__name__)

    async def aclose(self) -> None:
        await self._store.aclose()

    # --- 读写转发 ---
    async def create_session(self, *, title: str | None = None) -> Session:
        return await self._store.create_session(title=title)

    async def get_session(self, session_id: str) -> Session:
        return await self._store.get_session(session_id)

    async def list_sessions(self, *, offset: int = 0, limit: int = 50) -> list[Session]:
        return await self._store.list_sessions(offset=offset, limit=limit)

    async def count_sessions(self) -> int:
        return await self._store.count_sessions()

    async def delete_session(self, session_id: str) -> None:
        await self._store.delete_session(session_id)

    async def add_message(self, session_id: str, message: Message) -> None:
        await self._store.add_message(session_id, message)

    async def get_messages(self, session_id: str) -> list[Message]:
        return await self._store.get_messages(session_id)

    async def exists(self, session_id: str) -> bool:
        return await self._store.exists(session_id)

    async def ensure_exists(self, session_id: str) -> None:
        await self._store.ensure_exists(session_id)