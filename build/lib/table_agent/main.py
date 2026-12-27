from contextlib import asynccontextmanager
import os

from fastapi import FastAPI

from table_agent.api.deps import init_context, shutdown_context
from table_agent.api.routes import chat, sessions, tables
from table_agent.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

@asynccontextmanager
async def _lifespan(app: FastAPI):
    setup_logging()
    ctx = await init_context()
    app.state.ctx = ctx
    logger.info("table-agent started")
    try:
        yield
    finally:
        await shutdown_context(ctx)
        logger.info("table-agent stopped")
        

app = FastAPI(
    title="Excel Agent",
    description="Excel Agent, 支持Excel表格文件的读写以及数据分析",
    version="1.0.0",
    lifespan=_lifespan
)

app.include_router(chat.router, prefix="/api/v1")
app.include_router(sessions.router, prefix="/api/v1")
app.include_router(tables.router, prefix="/api/v1")

# --- 系统探针 ---
@app.get("/health", tags=["system"], summary="存活探针")
async def health() -> dict:
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "table_agent.main:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").lower() == "true",
    )