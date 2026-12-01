"""Modular FastAPI routers package for PulseTask."""

from .health import router as health_router
from .auth import router as auth_router
from .tasks import router as tasks_router
from .ai import router as ai_router

__all__ = ["health_router", "auth_router", "tasks_router", "ai_router"]
