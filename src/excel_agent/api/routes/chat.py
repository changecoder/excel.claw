from typing import Any, AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import json

from excel_agent.api.deps import AppContext
from excel_agent.api.schemas.chat import ChatRequest, ChatResponse
from excel_agent.core.exceptions import ExcelAgentError
from excel_agent.core.logging import get_logger


router = APIRouter(prefix="/chat", tags=["chat"])

logger = get_logger(__name__)

def _ctx(request: Request) -> AppContext:
    return request.app.state.ctx

def _to_response(session_id: str, result: Any) -> ChatResponse:
    """将 Agent 返回的领域对象转为 HTTP 响应模型。"""

    return ChatResponse(
        session_id=session_id,
        answer=result.answer,
    )

def _sse_data(payload: Any) -> str:
    """构造一条 SSE data 帧。"""
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"

@router.post("", response_model=ChatResponse, summary="非流式问答")
async def chat(request: Request, body: ChatRequest) -> ChatResponse:
    ctx = _ctx(request)
    result = await ctx.table_agent.answer(
        session_id=body.session_id,
        question=body.question,
    )
    return _to_response(body.session_id, result)

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",       # 禁止 nginx 缓冲，保证逐 token 推送
}

async def _sse_stream(
    agent: Any,
    session_id: str,
    question: str,
    request: Request,
) -> AsyncIterator[str]:
    """将 Agent 的异步文本流包装为 SSE 帧。

    事件协议：
      data: {"type": "answer", "answer": "..."}   流式回答
      data: {"type": "tool", "tool": {...}}   流式工具调用 
      data: {"type": "done"}                      正常结束
      data: {"type": "error", "message": "..."}   流中错误
    """
    try:
        payload: dict[str, Any] | None = None

        async for chunk in agent.astream_answer(
            session_id=session_id,
            question=question,
        ):
            # 客户端断开时及时停止，避免继续消耗 LLM token
            if await request.is_disconnected():
                logger.info("client disconnected mid-stream, session=%s", session_id)
                return
        
            if chunk.answer is not None:
                payload = {"type": "answer", "answer": chunk.answer}
            elif chunk.tool is not None:
                payload = {"type": "tool", "tool": chunk.tool.dict(exclude_none=True)}
     
        if payload is not None:
            yield _sse_data(payload)

        yield _sse_data({"type": "done"})

    except ExcelAgentError as exc:
        # 流已开始，HTTP 状态码无法再改，用 SSE 事件传递领域错误
        logger.warning("stream domain error code=%s: %s", exc.code, exc)
        yield _sse_data({"type": "error", "code": exc.code, "message": str(exc)})
    
    except Exception:
        logger.exception("stream unexpected error, session=%s", session_id)
        yield _sse_data({"type": "error", "code": "internal_error", "message": "internal error"})

@router.post(
    "/stream",
    summary="SSE 流式问答",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def chat_stream(request: Request, body: ChatRequest) -> StreamingResponse:
    ctx = _ctx(request)

    return StreamingResponse(
        _sse_stream(ctx.table_agent, body.session_id, body.question, request),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )