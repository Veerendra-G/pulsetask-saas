"""Async AI router for voice task parsing and authenticated two-way personal assistant."""

import os
from typing import Any, List
from fastapi import APIRouter, Depends, HTTPException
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
    row_to_task_dict,
)

router = APIRouter(prefix="/ai", tags=["AI"])


@router.post("/parse-task", response_model=AIParseTaskResponse)
async def ai_parse_task(
    payload: AIParseTaskRequest,
    current_user: dict = Depends(get_current_user_required),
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
        )

    if not result:
        result = heuristic_parse_task(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=payload.existingProjects,
        )

    return AIParseTaskResponse(**result)


@router.post("/assistant", response_model=AIAssistantResponse)
async def ai_assistant(
    payload: AIAssistantRequest,
    current_user: dict = Depends(get_current_user_required),
    conn: Any = Depends(get_db),
):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Spoken instruction text is required.")

    # Load authoritative tasks from the database for the authenticated user
    db_tasks: List[dict] = []
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM tasks WHERE user_id = %s ORDER BY created_at DESC LIMIT 50;",
                (current_user["id"],),
            )
            db_tasks = [row_to_task_dict(row) for row in cur.fetchall()]
    except Exception:
        db_tasks = []

    tasks = db_tasks if db_tasks else (payload.tasks or [])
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
        )

    if not result:
        result = heuristic_assistant(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=projects,
            tasks=tasks,
        )

    return AIAssistantResponse(**result)
