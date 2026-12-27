from typing import OrderedDict
import uuid

from table_agent.core.exceptions import SessionNotFoundError
from table_agent.session.base import Session, SessionStore, Message


class MemoryStore(SessionStore):
    def __init__(self) -> None:
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._messages: dict[str, list[Message]] = {}

    async def create_session(self, *, title: str | None = None) -> Session:
        session = Session(id=f"sess_{uuid.uuid4().hex[:12]}", title=title)
        self._sessions[session.id] = session
        self._messages[session.id] = []
        return session

    async def get_session(self, session_id: str) -> Session:
        try:
            return self._sessions[session_id]
        except KeyError:
            raise SessionNotFoundError(session_id) from None

    async def list_sessions(self, *, offset: int = 0, limit: int = 50) -> list[Session]:
        # 最新创建的排在前面
        ordered = list(self._sessions.values())[::-1]
        return ordered[offset : offset + limit]

    async def count_sessions(self) -> int:
        return len(self._sessions)

    async def delete_session(self, session_id: str) -> None:
        try:
            del self._sessions[session_id]
            del self._messages[session_id]
        except KeyError:
            raise SessionNotFoundError(session_id) from None

    async def add_message(self, session_id: str, message: Message) -> None:
        if session_id not in self._sessions:
            raise SessionNotFoundError(session_id)
        self._messages[session_id].append(message)
        self._sessions[session_id].updated_at = message.created_at

    async def get_messages(self, session_id: str) -> list[Message]:
        await self.get_session(session_id)
        return list(self._messages.get(session_id, []))