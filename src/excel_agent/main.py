import os

from fastapi import FastAPI, HTTPException, Request

from excel_agent.api.deps import AppContext
from excel_agent.api.routes import chat, sessions

def create_app() -> FastAPI:
    app = FastAPI(
        title="Excel Agent",
        description="An agent that can read and write Excel files.",
        version="0.1.0",
    )

    app.include_router(chat.router, prefix="/api/v1")
    app.include_router(sessions.router, prefix="/api/v1")

    # --- 系统探针 ---
    @app.get("/health", tags=["system"], summary="存活探针")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/ready", tags=["system"], summary="就绪探针")
    async def ready(request: Request) -> dict:
        ctx: AppContext = request.app.state.ctx
        checks = await ctx.health_check()
        if not all(checks.values()):
            raise HTTPException(status_code=503, detail={"checks": checks})
        return {"status": "ready", "checks": checks}

    return app

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "excel_agent.main:create_app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").lower() == "true",
    )