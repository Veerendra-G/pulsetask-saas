"""Async AI router for voice task parsing and authenticated two-way personal assistant."""

import asyncio
import json
import logging
import os
from typing import Any, List
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from psycopg2.extras import RealDictCursor

from auth import get_current_user_required
from models import (
    AIAssistantRequest,
    AIAssistantResponse,
    AIParseTaskRequest,
    AIParseTaskResponse,
)
from shared import (
    call_gemini_assistant_async,
    call_gemini_parse_task_async,
    get_db,
    heuristic_assistant,
    heuristic_parse_task,
    rate_limit,
    row_to_task_dict,
)

logger = logging.getLogger("pulsetask.ai")
router = APIRouter(prefix="/ai", tags=["AI"])


def _fetch_user_tasks_sync(conn: Any, user_id: str) -> List[dict]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT * FROM tasks WHERE user_id = %s ORDER BY created_at DESC LIMIT 200;",
            (user_id,),
        )
        return [row_to_task_dict(row) for row in cur.fetchall()]


@router.post("/parse-task", response_model=AIParseTaskResponse)
async def ai_parse_task(
    payload: AIParseTaskRequest,
    current_user: dict = Depends(get_current_user_required),
    _: None = Depends(rate_limit("ai_parse_task", max_requests=20, window_seconds=60)),
):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Voice transcript or task text is required.")

    api_key = payload.apiKey or os.environ.get("GEMINI_API_KEY")
    result = None
    if api_key:
        result = await call_gemini_parse_task_async(
            text=text,
            api_key=api_key,
            current_date_str=payload.currentDate,
            existing_projects=payload.existingProjects,
            language=payload.language or "en-US",
        )

    if not result:
        result = heuristic_parse_task(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=payload.existingProjects,
            language=payload.language or "en-US",
        )

    return AIParseTaskResponse(**result)


async def _resolve_assistant_response(
    payload: AIAssistantRequest,
    current_user: dict,
    conn: Any,
) -> AIAssistantResponse:
    """Shared assistant resolver used by both JSON and SSE streaming endpoints."""
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Spoken instruction text is required.")

    db_tasks: List[dict] = []
    try:
        db_tasks = await asyncio.to_thread(_fetch_user_tasks_sync, conn, current_user["id"])
    except Exception as exc:
        logger.warning("Failed to fetch user tasks for AI assistant: %s", exc)
        db_tasks = []

    tasks = db_tasks if db_tasks else ([t.model_dump() for t in payload.tasks] if payload.tasks else [])
    api_key = payload.apiKey or os.environ.get("GEMINI_API_KEY")
    projects = payload.existingProjects or []

    result = None
    if api_key:
        result = await call_gemini_assistant_async(
            text=text,
            api_key=api_key,
            current_date_str=payload.currentDate,
            existing_projects=projects,
            tasks=tasks,
            history=payload.history or [],
            language=payload.language or "en-US",
        )

    if not result:
        result = heuristic_assistant(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=projects,
            tasks=tasks,
            language=payload.language or "en-US",
        )

    return AIAssistantResponse(**result)


@router.post("/assistant", response_model=AIAssistantResponse)
async def ai_assistant(
    payload: AIAssistantRequest,
    current_user: dict = Depends(get_current_user_required),
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("ai_assistant", max_requests=20, window_seconds=60)),
):
    return await _resolve_assistant_response(payload, current_user, conn)


@router.post("/assistant/stream")
async def ai_assistant_stream(
    payload: AIAssistantRequest,
    current_user: dict = Depends(get_current_user_required),
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("ai_assistant", max_requests=20, window_seconds=60)),
):
    """Stream Server-Sent Events (SSE) for lower perceived voice latency."""
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Spoken instruction text is required.")

    async def event_stream():
        yield f"data: {json.dumps({'type': 'status', 'stage': 'thinking', 'message': 'Processing your request...'})}\n\n"
        resolved = await _resolve_assistant_response(payload, current_user, conn)
        yield f"data: {json.dumps({'type': 'result', 'payload': resolved.model_dump()})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
