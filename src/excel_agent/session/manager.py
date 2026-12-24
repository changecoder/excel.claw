
from excel_agent.core.config import SessionConfig
from excel_agent.core.exceptions import ConfigError
from excel_agent.core.logging import get_logger
from excel_agent.session.base import Session, SessionStore
from excel_agent.session.memory import MemoryStore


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
        
        raise ConfigError(f"unsupported session backend: {backend}",
                          code="config_invalid_session_backend")