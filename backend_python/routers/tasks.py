"""Task CRUD router with ownership isolation and PostgreSQL persistence."""

import json
import time
from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor

from auth import get_current_user_optional
from models import TaskCreate, TaskResponse, TaskUpdate
from shared import get_db, row_to_task_dict, validate_task_id

router = APIRouter(tags=["Tasks"])


def _verify_task_ownership(existing: dict, current_user: Optional[dict], action: str) -> None:
    """Enforce owner-only access on user-owned tasks."""
    owner_id = existing.get("user_id")
    if owner_id is not None:
        if not current_user:
            raise HTTPException(status_code=401, detail=f"Authentication required to {action} this task.")
        if owner_id != current_user["id"]:
            raise HTTPException(status_code=403, detail=f"Not authorized to {action} this task.")


@router.get("/tasks", response_model=List[TaskResponse])
async def get_tasks(
    current_user: Optional[dict] = Depends(get_current_user_optional),
    conn: Any = Depends(get_db),
):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if current_user:
                cur.execute(
                    "SELECT * FROM tasks WHERE user_id = %s ORDER BY created_at DESC;",
                    (current_user["id"],),
                )
            else:
                cur.execute("SELECT * FROM tasks WHERE user_id IS NULL ORDER BY created_at DESC;")
            return [row_to_task_dict(row) for row in cur.fetchall()]
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to fetch tasks.")


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    task: TaskCreate,
    current_user: Optional[dict] = Depends(get_current_user_optional),
    conn: Any = Depends(get_db),
):
    clean_title = (task.title or "").strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Task title cannot be empty.")

    if task.id is not None:
        validate_task_id(task.id)

    task_id = task.id or f"task-{int(time.time() * 1000)}"
    user_id = current_user["id"] if current_user else None

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO tasks (id, title, description, status, priority, project, due_date, tags, user_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    task_id,
                    clean_title,
                    task.description or "",
                    task.status or "todo",
                    task.priority or "medium",
                    task.project or "Engineering",
                    task.dueDate,
                    json.dumps(task.tags or []),
                    user_id,
                ),
            )
            row = cur.fetchone()
            conn.commit()
            return row_to_task_dict(row)
    except pg_errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=409, detail="A task with this ID already exists.")
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to create task.")


@router.put("/tasks/{task_id}", response_model=TaskResponse)
async def update_task(
    task_id: str,
    task: TaskUpdate,
    current_user: Optional[dict] = Depends(get_current_user_optional),
    conn: Any = Depends(get_db),
):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM tasks WHERE id = %s;", (task_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Task not found")

            _verify_task_ownership(existing, current_user, action="modify")

            title = task.title.strip() if task.title is not None else existing["title"]
            if not title:
                raise HTTPException(status_code=400, detail="Task title cannot be empty.")

            cur.execute(
                """
                UPDATE tasks
                SET title = %s, description = %s, status = %s, priority = %s, project = %s, due_date = %s, tags = %s
                WHERE id = %s
                RETURNING *;
                """,
                (
                    title,
                    task.description if task.description is not None else existing["description"],
                    task.status if task.status is not None else existing["status"],
                    task.priority if task.priority is not None else existing["priority"],
                    task.project if task.project is not None else existing["project"],
                    task.dueDate if task.dueDate is not None else existing["due_date"],
                    json.dumps(task.tags) if task.tags is not None else json.dumps(existing["tags"] or []),
                    task_id,
                ),
            )
            row = cur.fetchone()
            conn.commit()
            return row_to_task_dict(row)
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to update task.")


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    current_user: Optional[dict] = Depends(get_current_user_optional),
    conn: Any = Depends(get_db),
):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, user_id FROM tasks WHERE id = %s;", (task_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Task not found")

            _verify_task_ownership(existing, current_user, action="delete")

            cur.execute("DELETE FROM tasks WHERE id = %s RETURNING id;", (task_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Task not found")
            conn.commit()
            return {"success": True, "message": f"Task {task_id} deleted"}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to delete task.")


@router.delete("/tasks-clear/completed")
async def clear_completed_tasks(
    current_user: Optional[dict] = Depends(get_current_user_optional),
    conn: Any = Depends(get_db),
):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if current_user:
                cur.execute("DELETE FROM tasks WHERE status = 'completed' AND user_id = %s;", (current_user["id"],))
            else:
                cur.execute("DELETE FROM tasks WHERE status = 'completed' AND user_id IS NULL;")
            count = cur.rowcount
            conn.commit()
            return {"success": True, "deletedCount": count}
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to clear completed tasks.")
