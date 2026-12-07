from datetime import datetime
import re
from typing import List, Literal, Optional
from pydantic import BaseModel, EmailStr, Field, field_validator

_DUE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_due_date_value(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    if not s:
        return None
    if not _DUE_DATE_RE.match(s):
        raise ValueError("dueDate must be formatted as YYYY-MM-DD")
    datetime.strptime(s, "%Y-%m-%d")
    return s


class TaskBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=255, description="Title of the task")
    description: Optional[str] = Field(default="", max_length=5000, description="Detailed task description")
    status: Literal["todo", "in_progress", "review", "completed"] = Field(
        default="todo", description="Task status (todo, in_progress, review, completed)"
    )
    priority: Literal["low", "medium", "high", "urgent"] = Field(
        default="medium", description="Task priority (low, medium, high, urgent)"
    )
    project: Optional[str] = Field(default="Engineering", max_length=64, description="Project name")
    dueDate: Optional[str] = Field(default=None, max_length=32, description="Due date (YYYY-MM-DD)")
    tags: Optional[List[str]] = Field(default_factory=list, max_length=20, description="List of task tags")
    userId: Optional[str] = Field(default=None, max_length=64, description="Owner user ID")

    @field_validator("dueDate")
    @classmethod
    def check_due_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_due_date_value(v)


class TaskCreate(TaskBase):
    id: Optional[str] = Field(default=None, max_length=64, description="Optional custom ID")


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = Field(default=None, max_length=5000)
    status: Optional[Literal["todo", "in_progress", "review", "completed"]] = None
    priority: Optional[Literal["low", "medium", "high", "urgent"]] = None
    project: Optional[str] = Field(default=None, max_length=64)
    dueDate: Optional[str] = Field(default=None, max_length=32)
    tags: Optional[List[str]] = Field(default=None, max_length=20)

    @field_validator("dueDate")
    @classmethod
    def check_due_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_due_date_value(v)


class TaskResponse(TaskBase):
    id: str
    createdAt: Optional[datetime] = None

    class Config:
        from_attributes = True


# --- User Authentication Models ---
class UserRegister(BaseModel):
    email: EmailStr = Field(..., max_length=255, description="User email address")
    password: str = Field(..., min_length=6, max_length=72, description="User password (min 6, max 72 chars)")
    name: Optional[str] = Field(default="", max_length=255, description="User display name")


class UserLogin(BaseModel):
    email: EmailStr = Field(..., max_length=255, description="User email address")
    password: str = Field(..., min_length=1, max_length=72, description="User password")


class ForgotPasswordRequest(BaseModel):
    email: EmailStr = Field(..., max_length=255, description="Registered email address")


class ResetPasswordRequest(BaseModel):
    email: EmailStr = Field(..., max_length=255, description="Registered email address")
    new_password: str = Field(..., min_length=6, max_length=72, description="New password")
    token: Optional[str] = Field(default=None, description="Signed password reset token")


class RefreshTokenRequest(BaseModel):
    refreshToken: Optional[str] = Field(default=None, max_length=1024, description="Refresh token")


class GoogleAuthRequest(BaseModel):
    credential: Optional[str] = Field(default=None, max_length=4096, description="Verified Google ID token")
    clerkSessionId: Optional[str] = Field(default=None, max_length=128, description="Clerk active session ID")
    email: Optional[str] = Field(default=None, max_length=255, description="Hint email (never trusted alone)")
    name: Optional[str] = Field(default=None, max_length=255, description="Display name")
    picture: Optional[str] = Field(default=None, max_length=1024, description="Avatar URL")


class SocialAuthRequest(BaseModel):
    provider: str = Field(default="google", max_length=32, description="Social provider name: google")
    credential: Optional[str] = Field(default=None, max_length=4096, description="Verified Google ID token")
    clerkSessionId: Optional[str] = Field(default=None, max_length=128, description="Clerk active session ID")
    email: Optional[str] = Field(default=None, max_length=255, description="Hint email (never trusted alone)")
    name: Optional[str] = Field(default=None, max_length=255, description="Display name")
    picture: Optional[str] = Field(default=None, max_length=1024, description="Avatar URL")


class UserResponse(BaseModel):
    id: str
    email: str
    name: Optional[str] = ""
    avatarUrl: Optional[str] = None
    provider: Optional[str] = "local"
    preferredLang: Optional[str] = "en"
    createdAt: Optional[datetime] = None


class UserPreferencesUpdate(BaseModel):
    preferredLang: Literal["en", "te", "hi", "kn"]


class AuthResponse(BaseModel):
    token: str
    refreshToken: Optional[str] = None
    token_type: str = "bearer"
    user: UserResponse


_ALLOWED_AI_LANGUAGES = {
    "en-US", "en-GB", "en-IN", "te-IN", "hi-IN", "kn-IN", "es-ES", "fr-FR", "de-DE",
}
_LANG_SHORT_MAP = {
    "en": "en-US", "te": "te-IN", "hi": "hi-IN", "kn": "kn-IN",
    "es": "es-ES", "fr": "fr-FR", "de": "de-DE",
}


def _normalize_ai_language(v: Optional[str]) -> str:
    if v is None or not str(v).strip():
        return "en-US"
    raw = str(v).strip()
    if raw in _ALLOWED_AI_LANGUAGES:
        return raw
    short = raw.lower().split("-")[0]
    if short in _LANG_SHORT_MAP and len(raw) <= 5:
        return _LANG_SHORT_MAP[short]
    raise ValueError(f"Unsupported language tag: {raw}")


# --- AI Task Parsing Models ---
class AIParseTaskRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000, description="Voice transcript or task description")
    currentDate: Optional[str] = Field(default=None, max_length=32, description="Current client date YYYY-MM-DD")
    existingProjects: Optional[List[str]] = Field(default_factory=list, max_length=30)
    language: Optional[str] = Field(default="en-US", max_length=16, description="BCP-47 voice/UI language")
    apiKey: Optional[str] = Field(default=None, max_length=256, description="Optional Gemini API key")

    @field_validator("language")
    @classmethod
    def check_language(cls, v: Optional[str]) -> str:
        return _normalize_ai_language(v)


class AIParseTaskResponse(BaseModel):
    title: str
    description: Optional[str] = ""
    project: str = "Engineering"
    priority: str = "medium"
    dueDate: Optional[str] = None
    tags: List[str] = []
    source: str = "gemini"


# --- Two-Way Conversational Personal Assistant Models ---
class AssistantMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(..., max_length=2000)


class AssistantTaskContext(BaseModel):
    id: str = Field(..., max_length=64)
    title: str = Field(..., max_length=255)
    status: Optional[str] = Field(default="todo", max_length=32)
    priority: Optional[str] = Field(default="medium", max_length=16)
    project: Optional[str] = Field(default="Engineering", max_length=64)
    dueDate: Optional[str] = Field(default=None, max_length=32)


class AIAssistantRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000, description="User spoken instruction")
    currentDate: Optional[str] = Field(default=None, max_length=32)
    existingProjects: Optional[List[str]] = Field(default_factory=list, max_length=30)
    tasks: Optional[List[AssistantTaskContext]] = Field(default_factory=list, max_length=50, description="Current tasks context")
    history: Optional[List[AssistantMessage]] = Field(default_factory=list, max_length=20)
    language: Optional[str] = Field(default="en-US", max_length=16, description="BCP-47 voice/UI language")
    apiKey: Optional[str] = Field(default=None, max_length=256)

    @field_validator("language")
    @classmethod
    def check_language(cls, v: Optional[str]) -> str:
        return _normalize_ai_language(v)


class AIAssistantResponse(BaseModel):
    reply: str = Field(..., min_length=1, max_length=2000)
    action: Literal[
        "create_task",
        "complete_task",
        "delete_task",
        "confirm_delete",
        "update_task",
        "list_tasks",
        "chat",
    ] = "chat"
    taskData: Optional[dict] = None
    targetTaskId: Optional[str] = None
    updates: Optional[dict] = None
    source: str = "gemini"
    source: str = "gemini"
