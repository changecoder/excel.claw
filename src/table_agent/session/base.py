from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from table_agent.core.exceptions import SessionNotFoundError


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)

@dataclass
class Message:
    role: str 
    content: str
    created_at: datetime = field(default_factory=_utcnow)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass
class Session:
    id: str
    title: str | None = None
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)
    table_ids: list[str] = field(default_factory=list)

class SessionStore(ABC):
    """会话存储后端契约。所有方法均为异步。"""

    async def startup(self) -> None:
        """建立连接/创建表结构。默认无操作。"""

    async def aclose(self) -> None:
        """释放连接。默认无操作。"""

    @abstractmethod
    async def create_session(self, *, title: str | None = None) -> Session:
        ...

    @abstractmethod
    async def get_session(self, session_id: str) -> Session:
        ...

    @abstractmethod
    async def list_sessions(self, *, offset: int = 0, limit: int = 50) -> list[Session]:
        ...

    @abstractmethod
    async def count_sessions(self) -> int:
        ...

    @abstractmethod
    async def delete_session(self, session_id: str) -> None:
        ...

    @abstractmethod
    async def add_message(self, session_id: str, message: Message) -> None:
        ...

    @abstractmethod
    async def get_messages(self, session_id: str) -> list[Message]:
        ...
        
    async def exists(self, session_id: str) -> bool:
        try:
            await self.get_session(session_id)
            return True
        except SessionNotFoundError:
            return False

    async def ensure_exists(self, session_id: str) -> None:
        await self.get_session(session_id) 
