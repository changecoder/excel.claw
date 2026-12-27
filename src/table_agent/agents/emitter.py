import asyncio
from collections.abc import AsyncIterator
from typing import Any

from table_agent.agents.events import Event

class EventEmitter:
    """为一次问答流分配递增 seq，并收集事件供多消费者读取。"""

    def __init__(self) -> None:
        self._seq = 0

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def emit(self, event: Event) -> Event:
        event.seq = self.next_seq()
        return event

class EventQueue:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()

    def put(self, event: Event) -> None:
        self._queue.put_nowait(event)

    def close(self) -> None:
        self._queue.put_nowait(None)

    async def iter_events(self) -> AsyncIterator[Event]:
        while (event := await self._queue.get()) is not None:
            yield event