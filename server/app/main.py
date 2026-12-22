import json
import logging

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from app.schemas.chat_request import ChatRequest
from app.services.react_agent import async_run_react_agent

logger = logging.getLogger(__name__)

app = FastAPI(title="Excel Claw App", version="0.1.0")


@app.get("/")
def read_root():
    return {"message": "Hello World"}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/api/chat")
async def chat(req: ChatRequest):
    """
    流式聊天接口
    返回SSE流式响应，客户端可以逐步接收模型输出。
    事件类型：
      {"type": "thought", "text": "..."}      模型思考
      {"type": "action", "tool": "...", "input": {...}}  工具调用
      {"type": "observation", "text": "..."}  工具结果
      {"type": "final", "text": "..."}        最终答案
      {"type": "error", "text": "..."}        错误
    """
    async def event_generator():
        try:
            async for event in async_run_react_agent(
                user_query=req.prompt,
                history=req.history,
                max_iterations=10,
            ):
                payload = json.dumps(event, ensure_ascii=False)
                yield f"data: {payload}\n\n"
        except Exception as e:
            logger.exception("agent error")
            err = json.dumps({"type": "error", "text": str(e)}, ensure_ascii=False)
            yield f"data: {err}\n\n"
        finally:
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )