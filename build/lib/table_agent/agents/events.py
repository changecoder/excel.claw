import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal

EventType = Literal[
    "start",         # 任务开始
    "thinking",      # 模型思考/规划文本
    "tool_call",     # 准备调用工具
    "tool_result",   # 工具返回
    "token",         # 回答文本增量
    "table",         # 结构化表格结果
    "error",         # 领域错误
    "final",         # 最终结果（含完整 answer）
    "done",          # 流结束标记
]


SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


@dataclass
class Event:
    """统一事件信封。data 存放类型相关的业务字段。"""
    type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    seq: int = 0
    ts: float = field(default_factory=lambda: time.time())

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "seq": self.seq, "ts": self.ts, "data": self.data}


# ---- 具体事件构造器（可选，避免手写 dict）----

def start_event(session_id: str, question: str, seq: int = 0) -> Event:
    return Event("start", {"session_id": session_id, "question": question}, seq)


def thinking_event(text: str, seq: int = 0) -> Event:
    return Event("thinking", {"text": text}, seq)


def tool_call_event(tool: str, args: dict[str, Any], call_id: str, seq: int = 0) -> Event:
    return Event("tool_call", {"tool": tool, "args": args, "call_id": call_id}, seq)


def tool_result_event(
    call_id: str,
    tool: str,
    ok: bool,
    *,
    result: Any = None,
    error: str | None = None,
    elapsed_ms: int | None = None,
    seq: int = 0,
) -> Event:
    return Event(
        "tool_result",
        {
            "call_id": call_id,
            "tool": tool,
            "ok": ok,
            "result": result,
            "error": error,
            "elapsed_ms": elapsed_ms,
        },
        seq,
    )


def token_event(content: str, seq: int = 0) -> Event:
    return Event("token", {"content": content}, seq)


def table_event(records: list[dict[str, Any]], schema: dict[str, str], seq: int = 0) -> Event:
    return Event("table", {"data": records, "schema": schema}, seq)


def error_event(code: str, message: str, seq: int = 0) -> Event:
    return Event("error", {"code": code, "message": message}, seq)


def final_event(answer: str, seq: int = 0) -> Event:
    return Event("final", {"answer": answer}, seq)


def done_event(seq: int = 0) -> Event:
    return Event("done", {}, seq)

def encode_sse(event: Event) -> str:
    """把事件编码为一条 SSE data 帧。"""
    payload = json.dumps(event.to_dict(), ensure_ascii=False, default=str)
    return f"data: {payload}\n\n"