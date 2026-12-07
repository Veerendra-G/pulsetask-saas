"""PulseTask SaaS FastAPI Application Entry Point."""

import logging
import os
import sys
import uuid
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from routers import ai_router, auth_router, health_router, tasks_router

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

_IS_PROD = os.getenv("VERCEL") == "1" or os.getenv("ENV", "").lower() == "production"
_DOCS_ENABLED = (not _IS_PROD) or os.getenv("ENABLE_DOCS") == "1"

_DEFAULT_ORIGINS = [
    "https://pulsetask-saas-1zgj-seven.vercel.app",
    "http://localhost:3000",
    "http://localhost:8000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:5173",
]
_ENV_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
_CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX") or r"^https://pulsetask-saas-[a-z0-9-]+\.vercel\.app$"

app = FastAPI(
    title="PulseTask FastAPI Backend",
    description="Enterprise Python FastAPI SaaS backend connected to Neon Serverless PostgreSQL with JWT Authentication",
    version="2.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ENV_ORIGINS or _DEFAULT_ORIGINS,
    allow_origin_regex=_CORS_ORIGIN_REGEX,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_app_logger = logging.getLogger("pulsetask.api")


@app.middleware("http")
async def add_request_id_header(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


_ERROR_CODE_MAP = {
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}


def _derive_error_code(exc: HTTPException) -> str:
    detail = str(exc.detail or "").lower()
    if "already registered" in detail:
        return "EMAIL_ALREADY_REGISTERED"
    if "invalid email or password" in detail:
        return "INVALID_CREDENTIALS"
    if "oauth verification" in detail:
        return "OAUTH_VERIFICATION_FAILED"
    if "password reset token" in detail:
        return "INVALID_RESET_TOKEN"
    if "refresh token" in detail:
        return "INVALID_REFRESH_TOKEN"
    if "authentication required" in detail:
        return "AUTH_REQUIRED"
    return _ERROR_CODE_MAP.get(exc.status_code, f"HTTP_{exc.status_code}")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "errorCode": _derive_error_code(exc)},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "unknown")
    _app_logger.exception("Unhandled error on %s %s [request_id=%s]", request.method, request.url.path, request_id)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error.", "requestId": request_id},
    )


@app.get("/openapi.json", include_in_schema=False)
@app.get("/api/openapi.json", include_in_schema=False)
async def get_open_api_endpoint():
    if not _DOCS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    return JSONResponse(app.openapi())


@app.get("/docs", include_in_schema=False)
@app.get("/api/docs", include_in_schema=False)
async def swagger_ui():
    if not _DOCS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    return get_swagger_ui_html(openapi_url="/api/openapi.json", title="PulseTask API Docs")


@app.get("/redoc", include_in_schema=False)
@app.get("/api/redoc", include_in_schema=False)
async def redoc_ui():
    if not _DOCS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    return get_redoc_html(openapi_url="/api/openapi.json", title="PulseTask API ReDoc")


api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(tasks_router)
api_router.include_router(ai_router)

# Mount routers strictly under /api
app.include_router(api_router, prefix="/api")


def get_frontend_html() -> Path | None:
    candidates = [
        Path(__file__).resolve().parent / "index.html",
        Path(__file__).resolve().parent.parent / "index.html",
        Path("/var/task/index.html"),
        Path("/var/task/backend_python/index.html"),
    ]
    return next((p for p in candidates if p.exists()), None)


@app.get("/", include_in_schema=False)
async def serve_index():
    html_path = get_frontend_html()
    if html_path:
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>PulseTask React SaaS - Loading...</h1>")


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_spa(full_path: str):
    if full_path in ("docs", "redoc", "openapi.json") or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")
    html_path = get_frontend_html()
    if html_path:
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>PulseTask React SaaS - Loading...</h1>")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
