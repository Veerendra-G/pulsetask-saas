"""Shared utilities package for PulseTask FastAPI backend."""

from .validators import (
    EMAIL_REGEX,
    TASK_ID_REGEX,
    ALLOWED_TASK_UPDATE_FIELDS,
    validate_email_format,
    validate_task_id,
    verify_google_id_token,
    verify_clerk_session,
)
from .db_utils import (
    get_db,
    row_to_task_dict,
    row_to_user_dict,
)
from .nlp_utils import (
    heuristic_parse_task,
    heuristic_assistant,
    find_best_matching_task,
    call_gemini_parse_task_async,
    call_gemini_assistant_async,
)
from .rate_limit import rate_limit, rate_limiter
from .email_utils import send_password_reset_email

__all__ = [
    "EMAIL_REGEX",
    "TASK_ID_REGEX",
    "ALLOWED_TASK_UPDATE_FIELDS",
    "validate_email_format",
    "validate_task_id",
    "verify_google_id_token",
    "verify_clerk_session",
    "get_db",
    "row_to_task_dict",
    "row_to_user_dict",
    "heuristic_parse_task",
    "heuristic_assistant",
    "find_best_matching_task",
    "call_gemini_parse_task_async",
    "call_gemini_assistant_async",
    "rate_limit",
    "rate_limiter",
    "send_password_reset_email",
]
