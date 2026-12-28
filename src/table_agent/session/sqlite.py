"""SQLite-backed session and message persistence."""

import asyncio
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from table_agent.core.exceptions import SessionNotFoundError
from table_agent.session.base import Message, Session, SessionStore


def _serialize_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _deserialize_datetime(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        return result.replace(tzinfo=timezone.utc)
    return result


class SQLiteStore(SessionStore):
    """Persist sessions and messages in a local SQLite database."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    async def startup(self) -> None:
        await asyncio.to_thread(self._initialize_database)

    async def aclose(self) -> None:
        # Each operation owns and closes its SQLite connection.
        return None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize_database(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            with connection:
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY,
                        title TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        table_ids TEXT NOT NULL DEFAULT '[]'
                    );
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL
                            REFERENCES sessions(id) ON DELETE CASCADE,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_messages_session_id
                        ON messages(session_id, id);
                    """
                )

    async def create_session(self, *, title: str | None = None) -> Session:
        session = Session(id=f"sess_{uuid.uuid4().hex[:12]}", title=title)
        await asyncio.to_thread(self._insert_session, session)
        return session

    def _insert_session(self, session: Session) -> None:
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO sessions (
                        id, title, created_at, updated_at, table_ids
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        session.id,
                        session.title,
                        _serialize_datetime(session.created_at),
                        _serialize_datetime(session.updated_at),
                        json.dumps(session.table_ids),
                    ),
                )

    async def get_session(self, session_id: str) -> Session:
        return await asyncio.to_thread(self._get_session, session_id)

    def _get_session(self, session_id: str) -> Session:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if row is None:
            raise SessionNotFoundError(session_id)
        return self._session_from_row(row)

    async def list_sessions(
        self, *, offset: int = 0, limit: int = 50
    ) -> list[Session]:
        return await asyncio.to_thread(
            self._list_sessions, offset=offset, limit=limit
        )

    def _list_sessions(self, *, offset: int, limit: int) -> list[Session]:
        if offset < 0 or limit < 0:
            raise ValueError("offset and limit must be non-negative")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT * FROM sessions
                ORDER BY created_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._session_from_row(row) for row in rows]

    async def count_sessions(self) -> int:
        return await asyncio.to_thread(self._count_sessions)

    def _count_sessions(self) -> int:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM sessions"
            ).fetchone()
        return int(row["total"])

    async def delete_session(self, session_id: str) -> None:
        await asyncio.to_thread(self._delete_session, session_id)

    def _delete_session(self, session_id: str) -> None:
        with closing(self._connect()) as connection:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM sessions WHERE id = ?", (session_id,)
                )
                if cursor.rowcount == 0:
                    raise SessionNotFoundError(session_id)

    async def add_message(self, session_id: str, message: Message) -> None:
        await asyncio.to_thread(
            self._insert_message, session_id=session_id, message=message
        )

    def _insert_message(self, *, session_id: str, message: Message) -> None:
        with closing(self._connect()) as connection:
            with connection:
                session = connection.execute(
                    "SELECT 1 FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if session is None:
                    raise SessionNotFoundError(session_id)
                connection.execute(
                    """
                    INSERT INTO messages (
                        session_id, role, content, created_at, metadata
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        message.role,
                        message.content,
                        _serialize_datetime(message.created_at),
                        json.dumps(message.metadata, ensure_ascii=False),
                    ),
                )
                connection.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (_serialize_datetime(message.created_at), session_id),
                )

    async def get_messages(self, session_id: str) -> list[Message]:
        return await asyncio.to_thread(self._get_messages, session_id)

    def _get_messages(self, session_id: str) -> list[Message]:
        with closing(self._connect()) as connection:
            session = connection.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if session is None:
                raise SessionNotFoundError(session_id)
            rows = connection.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [self._message_from_row(row) for row in rows]

    async def exists(self, session_id: str) -> bool:
        return await asyncio.to_thread(self._exists, session_id)

    def _exists(self, session_id: str) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return row is not None

    @staticmethod
    def _session_from_row(row: sqlite3.Row) -> Session:
        table_ids: Any = json.loads(row["table_ids"])
        if not isinstance(table_ids, list) or not all(
            isinstance(table_id, str) for table_id in table_ids
        ):
            raise ValueError(f"invalid table_ids for session {row['id']}")
        return Session(
            id=row["id"],
            title=row["title"],
            created_at=_deserialize_datetime(row["created_at"]),
            updated_at=_deserialize_datetime(row["updated_at"]),
            table_ids=table_ids,
        )

    @staticmethod
    def _message_from_row(row: sqlite3.Row) -> Message:
        metadata: Any = json.loads(row["metadata"])
        if not isinstance(metadata, dict):
            raise ValueError(f"invalid metadata for message {row['id']}")
        return Message(
            role=row["role"],
            content=row["content"],
            created_at=_deserialize_datetime(row["created_at"]),
            metadata=metadata,
        )
