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
    is_prod = os.getenv("VERCEL") == "1" or os.getenv("ENV", "").lower() == "production"
    payload = {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "unavailable",
    }
    if not is_prod:
        payload.update({
            "service": "PulseTask FastAPI Backend",
            "version": "2.0.0",
            "auth": "JWT + bcrypt enabled" if os.getenv("JWT_SECRET") else "JWT_SECRET not configured",
        })
    return payload
