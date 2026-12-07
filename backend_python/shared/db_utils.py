"""Shared database dependency and row-mapping helpers."""

from typing import Any, Dict, Generator, Optional
from database import get_db_connection


def get_db() -> Generator[Any, None, None]:
    """Yield a PostgreSQL connection, rolling back on errors and always closing."""
    conn = get_db_connection()
    try:
        yield conn
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def row_to_task_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a PostgreSQL task row into the API response dictionary."""
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row.get("description") or "",
        "status": row.get("status") or "todo",
        "priority": row.get("priority") or "medium",
        "project": row.get("project") or "Engineering",
        "dueDate": row.get("due_date"),
        "tags": row.get("tags") or [],
        "userId": row.get("user_id"),
        "createdAt": row.get("created_at"),
    }


def row_to_user_dict(
    row: Dict[str, Any],
    picture_override: Optional[str] = None,
    provider_default: str = "local",
) -> Dict[str, Any]:
    """Normalize a PostgreSQL user row into the API response dictionary."""
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row.get("name") or "",
        "avatarUrl": picture_override or row.get("avatar_url"),
        "provider": row.get("provider") or provider_default,
        "preferredLang": row.get("preferred_lang") or "en",
        "createdAt": row.get("created_at"),
    }
