from fastapi import APIRouter, Request

from table_agent.api.deps import AppContext
from table_agent.api.schemas.session import MessageItem, SessionCreateRequest, SessionDetailResponse, SessionListResponse, SessionResponse
from table_agent.core.logging import get_logger


logger = get_logger(__name__)
router = APIRouter(prefix="/sessions", tags=["sessions"])

def _ctx(request: Request) -> AppContext:
    return request.app.state.ctx

@router.post("", response_model=SessionResponse, status_code=201, summary="创建会话")
async def create_session(request: Request, body: SessionCreateRequest | None = None) -> SessionResponse:
    ctx = _ctx(request)
    session = await ctx.session_manager.create_session(
        title=body.title if body else None,
    )
    return SessionResponse(
        id=session.id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        table_ids=list(session.table_ids),
    )

@router.get("", response_model=SessionListResponse, summary="列出会话")
async def list_sessions(
    request: Request,
    offset: int = 0,
    limit: int = 50,
) -> SessionListResponse:
    ctx = _ctx(request)
    sessions = await ctx.session_manager.list_sessions(offset=offset, limit=limit)
    total = await ctx.session_manager.count_sessions()
    session_responses = []
    for session in sessions:
        table_ids = await ctx.table_service.list_tables(
            session_id=session.id
        )
        session_responses.append(
            SessionResponse(
                id=session.id,
                title=session.title,
                created_at=session.created_at,
                updated_at=session.updated_at,
                table_ids=table_ids,
            )
        )
    return SessionListResponse(sessions=session_responses, total=total)

@router.get("/{session_id}", response_model=SessionDetailResponse, summary="会话详情")
async def get_session(request: Request, session_id: str) -> SessionDetailResponse:
    ctx = _ctx(request)
    session = await ctx.session_manager.get_session(session_id)
    messages = await ctx.session_manager.get_messages(session_id)
    table_ids = await ctx.table_service.list_tables(session_id=session_id)

    return SessionDetailResponse(
        id=session.id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        table_ids=table_ids,
        messages=[
            MessageItem(
                role=m.role,
                content=m.content,
                created_at=m.created_at,
                metadata=m.metadata or {},
            )
            for m in messages
        ],
    )

@router.delete("/{session_id}", status_code=204, summary="删除会话")
async def delete_session(request: Request, session_id: str) -> None:
    ctx = _ctx(request)
    await ctx.session_manager.ensure_exists(session_id)
    await ctx.table_service.release_session(session_id)
    await ctx.session_manager.delete_session(session_id)