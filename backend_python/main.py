import os
import re
import json
import time
from pathlib import Path
from typing import Any, List, Optional
from fastapi import FastAPI, APIRouter, HTTPException, status, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor

from database import get_db_connection, init_db
from models import (
    TaskCreate, TaskUpdate, TaskResponse,
    UserRegister, UserLogin, ForgotPasswordRequest, ResetPasswordRequest, GoogleAuthRequest, SocialAuthRequest, UserResponse, AuthResponse,
    AIParseTaskRequest, AIParseTaskResponse,
    AssistantMessage, AIAssistantRequest, AIAssistantResponse
)
from auth import (
    hash_password, verify_password, create_access_token,
    get_current_user_optional, get_current_user_required
)

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")

def validate_email_format(email: str) -> str:
    if not email:
        raise HTTPException(status_code=400, detail="A valid email address is required.")
    cleaned = email.strip().lower()
    if not EMAIL_REGEX.match(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Invalid email format. Please provide a complete email address (e.g. name@gmail.com)."
        )
    domain_part = cleaned.split("@")[1]
    if "." not in domain_part or len(domain_part.split(".")[-1]) < 2:
        raise HTTPException(
            status_code=400,
            detail="Invalid email domain. Please enter a valid email address with a domain extension (e.g. name@gmail.com)."
        )
    return cleaned

app = FastAPI(
    title="PulseTask FastAPI Backend",
    description="Enterprise Python FastAPI SaaS backend connected to Neon Serverless PostgreSQL with JWT Authentication",
    version="2.0.0",
    docs_url=None,   # We define explicit handlers below for /docs and /api/docs
    redoc_url=None,
    openapi_url=None
)

# Enable CORS for React frontend (Vercel, localhost, mobile)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://pulsetask-saas-1zgj-seven.vercel.app",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_db():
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

@app.on_event("startup")
def on_startup():
    init_db()

# --- Interactive Swagger Docs & OpenAPI Endpoints (support both /docs and /api/docs) ---
@app.get("/openapi.json", include_in_schema=False)
@app.get("/api/openapi.json", include_in_schema=False)
def get_open_api_endpoint():
    return JSONResponse(app.openapi())

@app.get("/docs", include_in_schema=False)
@app.get("/api/docs", include_in_schema=False)
def swagger_ui():
    return get_swagger_ui_html(openapi_url="/api/openapi.json", title="PulseTask API Docs")

@app.get("/redoc", include_in_schema=False)
@app.get("/api/redoc", include_in_schema=False)
def redoc_ui():
    return get_redoc_html(openapi_url="/api/openapi.json", title="PulseTask API ReDoc")

# Create API Router to support both /api/... and direct /... calls
router = APIRouter()

@router.get("/health", tags=["System"])
def health_check():
    db_state = "Neon PostgreSQL connected"
    overall_status = "ok"
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
    except Exception:
        overall_status = "degraded"
        db_state = "Neon PostgreSQL unavailable"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return {
        "status": overall_status,
        "service": "PulseTask FastAPI Backend",
        "version": "2.0.0",
        "runtime": "Python 3.12",
        "database": db_state,
        "auth": "JWT + bcrypt enabled"
    }

# ==========================================
# --- Authentication Endpoints ---
# ==========================================

@router.post("/auth/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED, tags=["Authentication"])
def register(user_data: UserRegister, conn: Any = Depends(get_db)):
    email = validate_email_format(user_data.email)
    if not user_data.password.strip() or len(user_data.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 non-whitespace characters.")

    user_id = f"user-{int(time.time() * 1000)}"
    hashed = hash_password(user_data.password)
    name = (user_data.name or email.split("@")[0]).strip()

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE email = %s;", (email,))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")

            cur.execute("""
                INSERT INTO users (id, email, password_hash, name)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, name, created_at;
            """, (user_id, email, hashed, name))
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")
            conn.commit()

            token = create_access_token(user_id=user_row["id"], email=user_row["email"], name=user_row["name"])
            return {
                "token": token,
                "token_type": "bearer",
                "user": {
                    "id": user_row["id"],
                    "email": user_row["email"],
                    "name": user_row["name"] or "",
                    "createdAt": user_row["created_at"]
                }
            }
    except HTTPException:
        raise
    except pg_errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Registration failed due to an internal error.")

@router.post("/auth/login", response_model=AuthResponse, tags=["Authentication"])
def login(creds: UserLogin, conn: Any = Depends(get_db)):
    email = validate_email_format(creds.email)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()

            if not user_row or not verify_password(creds.password, user_row["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid email or password.")

            token = create_access_token(user_id=user_row["id"], email=user_row["email"], name=user_row["name"])
            return {
                "token": token,
                "token_type": "bearer",
                "user": {
                    "id": user_row["id"],
                    "email": user_row["email"],
                    "name": user_row["name"] or "",
                    "createdAt": user_row["created_at"]
                }
            }
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Login failed due to an internal error.")

@router.post("/auth/forgot-password", tags=["Authentication"])
def forgot_password(payload: ForgotPasswordRequest, conn: Any = Depends(get_db)):
    email = validate_email_format(payload.email)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, email, name FROM users WHERE email = %s;", (email,))
            _ = cur.fetchone()
    except Exception:
        pass

    return {
        "success": True,
        "email": email,
        "message": "If an account exists for that email, password reset instructions have been sent."
    }

@router.post("/auth/reset-password", tags=["Authentication"])
def reset_password(payload: ResetPasswordRequest, conn: Any = Depends(get_db)):
    from auth import decode_access_token
    email = validate_email_format(payload.email)
    if not payload.token:
        raise HTTPException(status_code=400, detail="A valid password reset token is required.")
    token_data = decode_access_token(payload.token)
    if not token_data or (token_data.get("email") or "").lower() != email:
        raise HTTPException(status_code=401, detail="Invalid or expired password reset token.")

    new_pwd = payload.new_password
    if not new_pwd.strip() or len(new_pwd) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 non-whitespace characters.")

    new_hash = hash_password(new_pwd)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE email = %s;", (email,))
            user = cur.fetchone()
            if not user:
                raise HTTPException(status_code=404, detail="No account found with this email address.")

            cur.execute("UPDATE users SET password_hash = %s WHERE email = %s;", (new_hash, email))
            conn.commit()
        return {"success": True, "message": "Password updated successfully! You can now sign in with your new password."}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to reset password.")

@router.post("/auth/social", response_model=AuthResponse, tags=["Authentication"])
def social_auth(payload: SocialAuthRequest):
    provider = (payload.provider or "google").strip().lower()
    email = (payload.email or "").strip().lower()
    name = (payload.name or "").strip()
    picture = payload.picture

    # If Google credential JWT is provided from GIS client, decode payload safely
    if payload.credential and provider == "google":
        try:
            import base64
            parts = payload.credential.split(".")
            if len(parts) >= 2:
                payload_b64 = parts[1]
                payload_b64 += "=" * (-len(payload_b64) % 4)
                decoded_bytes = base64.urlsafe_b64decode(payload_b64)
                token_info = json.loads(decoded_bytes.decode("utf-8"))
                email = token_info.get("email", email).strip().lower()
                name = token_info.get("name", token_info.get("given_name", name)).strip()
                picture = token_info.get("picture", picture)
        except Exception as e:
            print(f"Warning decoding Google credential: {e}")

    # Strictly validate email format (never auto-append or allow invalid email like test@gmail)
    email = validate_email_format(email)

    if not name:
        name = email.split("@")[0].replace(".", " ").replace("_", " ").title()

    try:
        conn = get_db_connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Check if user already exists
            cur.execute("SELECT * FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()

            if not user_row:
                user_id = f"user-{provider}-{int(time.time() * 1000)}"
                dummy_hash = f"{provider}_oauth_{int(time.time())}"
                cur.execute("""
                    INSERT INTO users (id, email, password_hash, name, avatar_url, provider)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, email, name, avatar_url, provider, created_at;
                """, (user_id, email, dummy_hash, name, picture, provider))
                user_row = cur.fetchone()
                conn.commit()
            else:
                if picture and not user_row.get("avatar_url"):
                    try:
                        cur.execute("UPDATE users SET avatar_url = %s, provider = %s WHERE id = %s;", (picture, provider, user_row["id"]))
                        conn.commit()
                    except Exception:
                        pass

            conn.close()

            token = create_access_token(user_id=user_row["id"], email=user_row["email"], name=user_row["name"])
            return {
                "token": token,
                "token_type": "bearer",
                "user": {
                    "id": user_row["id"],
                    "email": user_row["email"],
                    "name": user_row["name"] or "",
                    "avatarUrl": picture or user_row.get("avatar_url"),
                    "provider": user_row.get("provider") or provider,
                    "createdAt": user_row.get("created_at")
                }
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{provider.capitalize()} sign in failed: {str(e)}")

@router.post("/auth/google", response_model=AuthResponse, tags=["Authentication"])
def google_auth(payload: GoogleAuthRequest):
    email = (payload.email or "").strip().lower()
    name = (payload.name or "").strip()
    picture = payload.picture

    # If Google credential JWT is provided from GIS client, decode payload safely
    if payload.credential:
        try:
            import base64
            parts = payload.credential.split(".")
            if len(parts) >= 2:
                payload_b64 = parts[1]
                payload_b64 += "=" * (-len(payload_b64) % 4)
                decoded_bytes = base64.urlsafe_b64decode(payload_b64)
                token_info = json.loads(decoded_bytes.decode("utf-8"))
                email = token_info.get("email", email).strip().lower()
                name = token_info.get("name", token_info.get("given_name", name)).strip()
                picture = token_info.get("picture", picture)
        except Exception as e:
            print(f"Warning decoding Google credential: {e}")

    email = validate_email_format(email)

    if not name:
        name = email.split("@")[0].capitalize()

    try:
        conn = get_db_connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Check if user already exists
            cur.execute("SELECT * FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()

            if not user_row:
                # Auto-register new Google user
                user_id = f"user-google-{int(time.time() * 1000)}"
                dummy_hash = f"google_oauth_{int(time.time())}"
                cur.execute("""
                    INSERT INTO users (id, email, password_hash, name, avatar_url, provider)
                    VALUES (%s, %s, %s, %s, %s, 'google')
                    RETURNING id, email, name, avatar_url, provider, created_at;
                """, (user_id, email, dummy_hash, name, picture))
                user_row = cur.fetchone()
                conn.commit()
            else:
                if picture and not user_row.get("avatar_url"):
                    try:
                        cur.execute("UPDATE users SET avatar_url = %s WHERE id = %s;", (picture, user_row["id"]))
                        conn.commit()
                    except Exception:
                        pass

            conn.close()

            token = create_access_token(user_id=user_row["id"], email=user_row["email"], name=user_row["name"])
            return {
                "token": token,
                "token_type": "bearer",
                "user": {
                    "id": user_row["id"],
                    "email": user_row["email"],
                    "name": user_row["name"] or "",
                    "avatarUrl": picture or user_row.get("avatar_url"),
                    "provider": user_row.get("provider") or "google",
                    "createdAt": user_row.get("created_at")
                }
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Google sign in failed: {str(e)}")

@router.get("/auth/me", response_model=UserResponse, tags=["Authentication"])
def get_current_user_profile(current_user: dict = Depends(get_current_user_required)):
    try:
        conn = get_db_connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, email, name, avatar_url, provider, created_at FROM users WHERE id = %s;", (current_user["id"],))
            user_row = cur.fetchone()
            conn.close()
            if not user_row:
                raise HTTPException(status_code=404, detail="User not found")
            return {
                "id": user_row["id"],
                "email": user_row["email"],
                "name": user_row["name"] or "",
                "avatarUrl": user_row.get("avatar_url"),
                "provider": user_row.get("provider") or "local",
                "createdAt": user_row["created_at"]
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch profile: {str(e)}")

# ==========================================
# --- Task CRUD Endpoints ---
# ==========================================

@router.get("/tasks", response_model=List[TaskResponse], tags=["Tasks"])
def get_tasks(current_user: Optional[dict] = Depends(get_current_user_optional), conn: Any = Depends(get_db)):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if current_user:
                # Logged in: Return ONLY this user's private tasks (strictly isolated)
                cur.execute("""
                    SELECT * FROM tasks 
                    WHERE user_id = %s 
                    ORDER BY created_at DESC;
                """, (current_user["id"],))
            else:
                # Guest mode: return demo/shared tasks
                cur.execute("SELECT * FROM tasks WHERE user_id IS NULL ORDER BY created_at DESC;")

            rows = cur.fetchall()
            tasks = []
            for row in rows:
                tasks.append({
                    "id": row["id"],
                    "title": row["title"],
                    "description": row.get("description") or "",
                    "status": row.get("status") or "todo",
                    "priority": row.get("priority") or "medium",
                    "project": row.get("project") or "Engineering",
                    "dueDate": row.get("due_date"),
                    "tags": row.get("tags") or [],
                    "userId": row.get("user_id"),
                    "createdAt": row.get("created_at")
                })
            return tasks
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to fetch tasks.")

TASK_ID_REGEX = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED, tags=["Tasks"])
def create_task(task: TaskCreate, current_user: Optional[dict] = Depends(get_current_user_optional), conn: Any = Depends(get_db)):
    clean_title = (task.title or "").strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Task title cannot be empty.")

    if task.id is not None and not TASK_ID_REGEX.match(task.id):
        raise HTTPException(status_code=400, detail="Invalid task ID format.")

    task_id = task.id or f"task-{int(time.time() * 1000)}"
    user_id = current_user["id"] if current_user else None

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                INSERT INTO tasks (id, title, description, status, priority, project, due_date, tags, user_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
            """, (
                task_id,
                clean_title,
                task.description or "",
                task.status or "todo",
                task.priority or "medium",
                task.project or "Engineering",
                task.dueDate,
                json.dumps(task.tags or []),
                user_id
            ))
            row = cur.fetchone()
            conn.commit()
            return {
                "id": row["id"],
                "title": row["title"],
                "description": row["description"] or "",
                "status": row["status"] or "todo",
                "priority": row["priority"] or "medium",
                "project": row["project"] or "Engineering",
                "dueDate": row["due_date"],
                "tags": row["tags"] or [],
                "userId": row.get("user_id"),
                "createdAt": row["created_at"]
            }
    except pg_errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=409, detail="A task with this ID already exists.")
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to create task.")

@router.put("/tasks/{task_id}", response_model=TaskResponse, tags=["Tasks"])
def update_task(task_id: str, task: TaskUpdate, current_user: Optional[dict] = Depends(get_current_user_optional), conn: Any = Depends(get_db)):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM tasks WHERE id = %s;", (task_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Task not found")

            owner_id = existing.get("user_id")
            if owner_id is not None:
                if not current_user:
                    raise HTTPException(status_code=401, detail="Authentication required to modify this task.")
                if owner_id != current_user["id"]:
                    raise HTTPException(status_code=403, detail="Not authorized to modify this task.")

            title = task.title.strip() if task.title is not None else existing["title"]
            if not title:
                raise HTTPException(status_code=400, detail="Task title cannot be empty.")
            description = task.description if task.description is not None else existing["description"]
            status_val = task.status if task.status is not None else existing["status"]
            priority = task.priority if task.priority is not None else existing["priority"]
            project = task.project if task.project is not None else existing["project"]
            due_date = task.dueDate if task.dueDate is not None else existing["due_date"]
            tags = json.dumps(task.tags) if task.tags is not None else json.dumps(existing["tags"] or [])

            cur.execute("""
                UPDATE tasks
                SET title = %s, description = %s, status = %s, priority = %s, project = %s, due_date = %s, tags = %s
                WHERE id = %s
                RETURNING *;
            """, (title, description, status_val, priority, project, due_date, tags, task_id))
            row = cur.fetchone()
            conn.commit()
            return {
                "id": row["id"],
                "title": row["title"],
                "description": row["description"] or "",
                "status": row["status"] or "todo",
                "priority": row["priority"] or "medium",
                "project": row["project"] or "Engineering",
                "dueDate": row["due_date"],
                "tags": row["tags"] or [],
                "userId": row.get("user_id"),
                "createdAt": row["created_at"]
            }
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to update task.")

@router.delete("/tasks/{task_id}", tags=["Tasks"])
def delete_task(task_id: str, current_user: Optional[dict] = Depends(get_current_user_optional), conn: Any = Depends(get_db)):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, user_id FROM tasks WHERE id = %s;", (task_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Task not found")

            owner_id = existing.get("user_id")
            if owner_id is not None:
                if not current_user:
                    raise HTTPException(status_code=401, detail="Authentication required to delete this task.")
                if owner_id != current_user["id"]:
                    raise HTTPException(status_code=403, detail="Not authorized to delete this task.")

            cur.execute("DELETE FROM tasks WHERE id = %s RETURNING id;", (task_id,))
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Task not found")
            conn.commit()
            return {"success": True, "message": f"Task {task_id} deleted"}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to delete task.")

@router.delete("/tasks-clear/completed", tags=["Tasks"])
def clear_completed_tasks(current_user: Optional[dict] = Depends(get_current_user_optional), conn: Any = Depends(get_db)):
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

# --- AI Task Parser & Categorization (Gemini & Smart Heuristic) ---
def heuristic_parse_task(text: str, current_date_str: Optional[str] = None, existing_projects: Optional[List[str]] = None) -> dict:
    from datetime import datetime, timedelta

    today = datetime.now()
    if current_date_str:
        try:
            today = datetime.strptime(current_date_str, "%Y-%m-%d")
        except Exception:
            pass

    clean_text = text.strip()
    lower_text = clean_text.lower()

    # 1. Detect Priority
    priority = "medium"
    if any(w in lower_text for w in ["urgent", "asap", "emergency", "critical", "highest priority", "p0"]):
        priority = "urgent"
    elif any(w in lower_text for w in ["high priority", "important", "high", "crucial", "p1"]):
        priority = "high"
    elif any(w in lower_text for w in ["low priority", "low", "someday", "minor", "trivial", "when you can", "p3"]):
        priority = "low"

    # 2. Detect Due Date
    due_date = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    if "today" in lower_text or "tonight" in lower_text:
        due_date = today.strftime("%Y-%m-%d")
    elif "tomorrow" in lower_text:
        due_date = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    elif "day after tomorrow" in lower_text:
        due_date = (today + timedelta(days=2)).strftime("%Y-%m-%d")
    elif "next week" in lower_text:
        due_date = (today + timedelta(days=7)).strftime("%Y-%m-%d")
    else:
        weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        matched_day = False
        for idx, day in enumerate(weekdays):
            if f"next {day}" in lower_text or f"by {day}" in lower_text or f"on {day}" in lower_text or f"this {day}" in lower_text:
                days_ahead = idx - today.weekday()
                if days_ahead <= 0:
                    days_ahead += 7
                if f"next {day}" in lower_text:
                    days_ahead += 7
                due_date = (today + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
                matched_day = True
                break
        if not matched_day:
            in_days_match = re.search(r"in\s+(\d+)\s+days?", lower_text)
            if in_days_match:
                days = int(in_days_match.group(1))
                due_date = (today + timedelta(days=days)).strftime("%Y-%m-%d")

    # 3. Detect Project / Category
    project = "Engineering"
    projects_list = [p for p in (existing_projects or []) if p and p != "All Projects"]
    if not projects_list:
        projects_list = ["Engineering", "Design", "Marketing", "Security", "Executive", "Personal"]

    matched_explicit = False
    for p in projects_list:
        pattern = rf"\b(?:project|category|under|for|in)\s+{re.escape(p.lower())}\b"
        if re.search(pattern, lower_text):
            project = p
            matched_explicit = True
            break

    if not matched_explicit:
        category_keywords = {
            "Design": ["ui", "ux", "figma", "design", "prototype", "wireframe", "logo", "sketch", "mockup", "colors", "styling", "layout", "banner", "graphics"],
            "Marketing": ["marketing", "campaign", "seo", "blog", "twitter", "ads", "social", "email", "newsletter", "launch", "content", "promot", "sales", "outreach"],
            "Security": ["security", "audit", "vuln", "cve", "auth", "token", "ssl", "cert", "firewall", "encrypt", "compliance", "permission", "patch"],
            "Executive": ["meeting", "investor", "board", "budget", "finance", "strategy", "roadmap", "hire", "quarterly", "q4", "contract", "legal", "revenue"],
            "Personal": ["buy", "grocery", "doctor", "health", "workout", "gym", "medicine", "home", "dinner", "family", "car", "cleaning", "shopping", "gift"],
            "Engineering": ["code", "deploy", "bug", "fix", "api", "backend", "frontend", "server", "database", "redis", "postgres", "aws", "docker", "test", "ci", "git", "endpoint", "infrastructure", "release"]
        }
        scores = {}
        for cat, keywords in category_keywords.items():
            score = sum(1 for kw in keywords if re.search(rf"\b{kw}", lower_text))
            if re.search(rf"\b{re.escape(cat.lower())}\b", lower_text):
                score += 2
            scores[cat] = score

        best_cat = max(scores, key=scores.get)
        if scores[best_cat] > 0:
            for p in projects_list:
                if p.lower() == best_cat.lower():
                    project = p
                    break
            else:
                project = best_cat

    # 4. Clean Title
    title = clean_text
    leading_patterns = [
        r"^(?:please\s+)?(?:can\s+you\s+)?(?:add\s+(?:a\s+)?task\s+(?:to\s+)?|create\s+(?:a\s+)?task\s+(?:to\s+)?|schedule\s+(?:a\s+)?task\s+(?:to\s+)?|i\s+need\s+to\s+|remind\s+me\s+to\s+|make\s+a\s+task\s+to\s+|put\s+down\s+)",
        r"^(?:new\s+task\s*:?\s*|task\s*:?\s*|voice\s+task\s*:?\s*)"
    ]
    for lp in leading_patterns:
        title = re.sub(lp, "", title, flags=re.IGNORECASE).strip()

    trailing_patterns = [
        r"(?:\s+(?:by|due|on)?\s*(?:tomorrow|today|tonight|next\s+week|(?:next|this)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|in\s+\d+\s+days?))",
        r"(?:\s+(?:for|in|under)\s+(?:project|category\s+)?(?:engineering|design|marketing|security|executive|personal)\b|\s+(?:project|category)\s+(?:engineering|design|marketing|security|executive|personal)\b)",
        r"(?:\s+(?:with\s+)?(?:urgent|high|medium|low)\s+priority)",
        r"(?:\s+(?:priority\s+(?:urgent|high|medium|low)|asap|p0|p1|p2))"
    ]
    for tp in trailing_patterns:
        title = re.sub(tp, "", title, flags=re.IGNORECASE).strip()

    title = title.strip(" .,-!?;:")
    if not title:
        title = clean_text[:60]
    title = title[0].upper() + title[1:] if len(title) > 1 else title.upper()

    tags = []
    if project and project != "Engineering":
        tags.append(project.lower())
    words = [w.strip(" .,;!?") for w in lower_text.split() if len(w) > 3]
    stop_words = {"this", "that", "with", "from", "have", "make", "task", "need", "please", "tomorrow", "today", "project", "priority"}
    potential_tags = [w for w in words if w not in stop_words and w.isalpha()]
    for pt in potential_tags[:2]:
        if pt not in tags:
            tags.append(pt)

    return {
        "title": title,
        "description": f"Captured via voice mode on {today.strftime('%b %d, %Y')}.",
        "project": project,
        "priority": priority,
        "dueDate": due_date,
        "tags": tags[:3],
        "source": "heuristic"
    }

def call_gemini_parse_task(text: str, api_key: str, current_date_str: Optional[str] = None, existing_projects: Optional[List[str]] = None) -> Optional[dict]:
    import urllib.request
    from datetime import datetime

    current_date = current_date_str or datetime.now().strftime("%Y-%m-%d")
    projects_str = ", ".join([p for p in (existing_projects or []) if p and p != "All Projects"] or ["Engineering", "Design", "Marketing", "Security", "Executive", "Personal"])

    prompt = f"""You are an expert AI task manager assistant for PulseTask SaaS.
The current date is {current_date}.
The existing projects/categories in the workspace are: [{projects_str}].
Available priorities are: "urgent", "high", "medium", "low".

Analyze the following voice command or task transcription and output a clean JSON object:
Input: "{text}"

JSON schema required:
{{
  "title": "Concise, imperative task title (remove filler words like 'remind me to', 'please add a task to', 'with priority high', etc.)",
  "description": "Additional context or notes if mentioned (or empty string)",
  "project": "Best matching category from existing projects or standard categories (e.g. Engineering, Design, Marketing, Security, Executive, Personal)",
  "priority": "urgent" | "high" | "medium" | "low",
  "dueDate": "YYYY-MM-DD (calculated relative to {current_date}, e.g. tomorrow, next Monday, etc.)",
  "tags": ["1-3 relevant lowercase tags"]
}}
"""

    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1
        }
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key}
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates", [])
            if candidates:
                raw_json = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                result = json.loads(raw_json)
                if isinstance(result, dict):
                    result["source"] = "gemini"
                    if result.get("tags") is None:
                        result["tags"] = []
                    return AIParseTaskResponse(**result).model_dump()
    except Exception as e:
        print(f"Gemini API call notice: {type(e).__name__}")
        return None

@router.post("/ai/parse-task", response_model=AIParseTaskResponse, tags=["AI"])
def ai_parse_task(payload: AIParseTaskRequest, current_user: Optional[dict] = Depends(get_current_user_optional)):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Voice transcript or task text is required.")

    server_key = os.environ.get("GEMINI_API_KEY") if current_user else None
    api_key = payload.apiKey or server_key
    result = None
    if api_key:
        result = call_gemini_parse_task(
            text=text,
            api_key=api_key,
            current_date_str=payload.currentDate,
            existing_projects=payload.existingProjects
        )

    if not result:
        result = heuristic_parse_task(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=payload.existingProjects
        )

    return AIParseTaskResponse(**result)

def find_best_matching_task(query: str, tasks: List[dict]) -> Optional[dict]:
    if not tasks:
        return None
    q_words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in {"mark", "complete", "completed", "finish", "finished", "done", "delete", "remove", "cancel", "task", "the", "my", "as", "with", "please", "that", "this", "for", "from"}]
    if not q_words:
        return None
    best_task = None
    best_score = 0
    for t in tasks:
        title_l = (t.get("title") or "").lower()
        score = sum(1 for w in q_words if w in title_l or (len(w) >= 4 and w[:4] in title_l))
        if score > best_score:
            best_score = score
            best_task = t
    return best_task if best_score > 0 else None

def heuristic_assistant(text: str, current_date_str: Optional[str], existing_projects: List[str], tasks: List[dict]) -> dict:
    from datetime import datetime
    today_str = current_date_str or datetime.now().strftime("%Y-%m-%d")
    lower = text.strip().lower()

    # 1. Greetings / conversational
    if re.match(r"^(?:hi|hello|hey|good morning|good afternoon|good evening|how are you|who are you|what can you do)\b", lower):
        open_count = sum(1 for t in tasks if t.get("status") != "completed")
        return {
            "reply": f"Hi! I'm your PulseTask personal assistant. You currently have {open_count} open tasks. You can ask me to add a task, check what's due today, or mark a task as done.",
            "action": "chat",
            "source": "heuristic"
        }

    if re.match(r"^(?:thanks|thank you|bye|goodbye|stop|nothing else|that's all)\b", lower):
        return {
            "reply": "You're welcome! Let me know whenever you need help managing your tasks.",
            "action": "chat",
            "source": "heuristic"
        }

    # 2. Complete task
    if re.search(r"\b(?:mark|complete|completed|finish|finished|done with)\b", lower) and not re.search(r"\b(?:add|create|new|remind)\b", lower):
        open_tasks = [t for t in tasks if t.get("status") != "completed"]
        match = find_best_matching_task(lower, open_tasks or tasks)
        if match:
            return {
                "reply": f"Done! I've marked '{match.get('title')}' as completed.",
                "action": "complete_task",
                "targetTaskId": match.get("id"),
                "updates": {"status": "completed"},
                "source": "heuristic"
            }
        return {
            "reply": "I couldn't find an open task matching that name. Could you say the task title again?",
            "action": "chat",
            "source": "heuristic"
        }

    # 3. Delete task
    if re.search(r"\b(?:delete|remove|trash|cancel)\b", lower) and not re.search(r"\b(?:add|create|new)\b", lower):
        match = find_best_matching_task(lower, tasks)
        if match:
            return {
                "reply": f"Got it. I've deleted '{match.get('title')}' from your workspace.",
                "action": "delete_task",
                "targetTaskId": match.get("id"),
                "source": "heuristic"
            }
        return {
            "reply": "I couldn't find a task matching that name to delete.",
            "action": "chat",
            "source": "heuristic"
        }

    # 4. List / Query / Summarize tasks (only if not explicitly adding/creating a task)
    is_explicit_create = bool(re.search(r"^\s*(?:please\s+)?(?:add|create|remind\s+me|schedule|new\s+task|make\s+a\s+task)\b", lower))
    if not is_explicit_create and re.search(r"\b(?:what(?:'s|\s+is|\s+are)?\s+(?:my\s+)?(?:tasks?|schedule|urgent|due)|what\s+tasks|what\s+do\s+i\s+have|list|show|read|check|how\s+many|any\s+tasks|my\s+schedule|summarize|summary|prioritize)\b", lower):
        open_tasks = [t for t in tasks if t.get("status") != "completed"]
        if "today" in lower:
            filtered = [t for t in open_tasks if t.get("dueDate") == today_str]
            label = "due today"
        elif "urgent" in lower or "high" in lower:
            filtered = [t for t in open_tasks if t.get("priority") in ("urgent", "high")]
            label = "high priority or urgent"
        else:
            proj_match = next((p for p in existing_projects if p != "All Projects" and p.lower() in lower), None)
            if proj_match:
                filtered = [t for t in open_tasks if (t.get("project") or "").lower() == proj_match.lower()]
                label = f"in {proj_match}"
            else:
                filtered = open_tasks
                label = "open"

        if not filtered:
            return {
                "reply": f"You have no {label} tasks right now. Would you like me to add one?",
                "action": "list_tasks",
                "source": "heuristic"
            }
        top_titles = ", ".join(t.get("title", "Untitled") for t in filtered[:3])
        more = f" plus {len(filtered) - 3} more" if len(filtered) > 3 else ""
        return {
            "reply": f"You have {len(filtered)} {label} tasks: {top_titles}{more}. Would you like to add or complete any of these?",
            "action": "list_tasks",
            "source": "heuristic"
        }

    # 5. Default: Create task
    parsed = heuristic_parse_task(text, current_date_str=today_str, existing_projects=existing_projects)
    return {
        "reply": f"Added '{parsed['title']}' to {parsed['project']} with {parsed['priority']} priority, due {parsed['dueDate']}. Anything else?",
        "action": "create_task",
        "taskData": parsed,
        "source": "heuristic"
    }

def call_gemini_assistant(text: str, api_key: str, current_date_str: Optional[str], existing_projects: List[str], tasks: List[dict], history: List[AssistantMessage]) -> Optional[dict]:
    import urllib.request
    from datetime import datetime

    current_date = current_date_str or datetime.now().strftime("%Y-%m-%d")
    projects_str = ", ".join([p for p in existing_projects if p and p != "All Projects"] or ["Engineering", "Design", "Marketing", "Security", "Executive", "Personal"])
    compact_tasks = [
        {
            "id": t.get("id"),
            "title": t.get("title"),
            "status": t.get("status"),
            "priority": t.get("priority"),
            "project": t.get("project"),
            "dueDate": t.get("dueDate")
        }
        for t in (tasks or [])[:25]
    ]
    history_lines = "\n".join(f"{m.role.upper()}: {m.text}" for m in (history or [])[-6:])

    prompt = f"""You are PulseTask AI, a warm, concise, helpful two-way voice personal assistant.
Current date: {current_date}
Available project categories: [{projects_str}]
Current workspace tasks JSON: {json.dumps(compact_tasks)}

Recent conversation:
{history_lines}

User just said: "{text}"

Decide the user's intent and respond ONLY with a valid JSON object matching this schema:
{{
  "reply": "Short, natural spoken response (1-2 sentences, friendly personal assistant tone, no markdown/asterisks)",
  "action": "create_task" | "complete_task" | "delete_task" | "update_task" | "list_tasks" | "chat",
  "taskData": {{
    "title": "Clean imperative title (only when action is create_task)",
    "description": "Context or empty string",
    "project": "Best matching category",
    "priority": "urgent" | "high" | "medium" | "low",
    "dueDate": "YYYY-MM-DD",
    "tags": ["tag1", "tag2"]
  }},
  "targetTaskId": "Exact task id from Current workspace tasks JSON when completing, deleting, or updating a task (else null)",
  "updates": {{ "status": "completed", "priority": "urgent" }}
}}
"""
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key}
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates", [])
            if candidates:
                raw_json = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                result = json.loads(raw_json)
                if isinstance(result, dict):
                    result["source"] = "gemini"
                    if isinstance(result.get("updates"), dict):
                        allowed = {"title", "description", "status", "priority", "project", "dueDate", "tags"}
                        result["updates"] = {k: v for k, v in result["updates"].items() if k in allowed}
                    return AIAssistantResponse(**result).model_dump()
    except Exception as e:
        print(f"Gemini assistant API notice: {type(e).__name__}")
        return None

@router.post("/ai/assistant", response_model=AIAssistantResponse, tags=["AI"])
def ai_assistant(payload: AIAssistantRequest, current_user: Optional[dict] = Depends(get_current_user_optional)):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Spoken instruction text is required.")

    server_key = os.environ.get("GEMINI_API_KEY") if current_user else None
    api_key = payload.apiKey or server_key
    projects = payload.existingProjects or []
    tasks = payload.tasks or []

    result = None
    if api_key:
        result = call_gemini_assistant(
            text=text,
            api_key=api_key,
            current_date_str=payload.currentDate,
            existing_projects=projects,
            tasks=tasks,
            history=payload.history or []
        )

    if not result:
        result = heuristic_assistant(
            text=text,
            current_date_str=payload.currentDate,
            existing_projects=projects,
            tasks=tasks
        )

    return AIAssistantResponse(**result)

# Mount the router on both /api and root so /api/tasks and /tasks both work
app.include_router(router, prefix="/api")
app.include_router(router, prefix="")

# Locate the React frontend HTML file
def get_frontend_html():
    candidates = [
        Path(__file__).resolve().parent / "index.html",
        Path(__file__).resolve().parent.parent / "index.html",
        Path("/var/task/index.html"),
        Path("/var/task/backend_python/index.html")
    ]
    for p in candidates:
        if p.exists():
            return p
    return None

@app.get("/", include_in_schema=False)
def serve_index():
    html_path = get_frontend_html()
    if html_path:
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>PulseTask React SaaS - Loading...</h1>")

@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str):
    if full_path in ("docs", "redoc", "openapi.json") or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")
    html_path = get_frontend_html()
    if html_path:
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>PulseTask React SaaS - Loading...</h1>")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
