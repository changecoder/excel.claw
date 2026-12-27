from typing import Any, AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import json

from table_agent.api.deps import AppContext
from table_agent.api.schemas.chat import ChatRequest, ChatResponse
from table_agent.core.exceptions import TableAgentError
from table_agent.core.logging import get_logger
from table_agent.agents.events import SSE_HEADERS, done_event, encode_sse, error_event

router = APIRouter(prefix="/chat", tags=["chat"])

logger = get_logger(__name__)

def _sse_data(payload: Any) -> str:
    """构造一条 SSE data 帧。"""
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"

async def _sse_stream(
    agent: Any,
    session_id: str,
    question: str,
    request: Request,
) -> AsyncIterator[str]:
    """把 Agent 事件流转成 SSE 文本流。"""
    try:
        async for event in agent.astream_events(session_id=session_id, question=question):
            if await request.is_disconnected():
                logger.info("client disconnected, session=%s", session_id)
                return
            yield encode_sse(event)
    except TableAgentError as exc:
        logger.warning("stream domain error code=%s: %s", exc.code, exc)
        yield encode_sse(error_event(exc.code, str(exc)))
        yield encode_sse(done_event())
    except Exception:
        logger.exception("stream unexpected error, session=%s", session_id)
        yield encode_sse(error_event("internal_error", "internal error"))
        yield encode_sse(done_event())

@router.post(
    "/stream",
    summary="SSE 流式问答",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def chat_stream(request: Request, body: ChatRequest) -> StreamingResponse:
    ctx: AppContext = request.app.state.ctx
    await ctx.session_manager.ensure_exists(body.session_id)

    return StreamingResponse(
        _sse_stream(ctx.table_agent, body.session_id, body.question, request),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )