"""System health check router."""

import asyncio
import os
from fastapi import APIRouter
from database import get_db_connection

router = APIRouter(tags=["System"])


def _probe_db_sync() -> bool:
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


@router.get("/health")
async def health_check():
    """Return service and Neon PostgreSQL database health status."""
    db_ok = await asyncio.to_thread(_probe_db_sync)
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "PulseTask FastAPI Backend",
        "version": "2.0.0",
        "runtime": "Python 3.12",
        "database": "Neon PostgreSQL connected" if db_ok else "Neon PostgreSQL unavailable",
        "auth": "JWT + bcrypt enabled" if os.getenv("JWT_SECRET") else "JWT_SECRET not configured",
    }
