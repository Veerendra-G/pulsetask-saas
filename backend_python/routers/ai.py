"""Async AI router for voice task parsing and two-way conversational personal assistant."""

import os
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user_optional
from models import (
    AIAssistantRequest,
    AIAssistantResponse,
    AIParseTaskRequest,
    AIParseTaskResponse,
)
from shared import (
    call_gemini_assistant_async,
    call_gemini_parse_task_async,
    heuristic_assistant,
    heuristic_parse_task,
)

router = APIRouter(prefix="/ai", tags=["AI"])


@router.post("/parse-task", response_model=AIParseTaskResponse)
async def ai_parse_task(
    payload: AIParseTaskRequest,
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Voice transcript or task text is required.")

    server_key = os.environ.get("GEMINI_API_KEY") if current_user else None
    api_key = payload.apiKey or server_key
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
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Spoken instruction text is required.")

    server_key = os.environ.get("GEMINI_API_KEY") if current_user else None
    api_key = payload.apiKey or server_key
    projects = payload.existingProjects or []
    tasks = payload.tasks or []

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
