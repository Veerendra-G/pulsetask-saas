"""Shared input validation and token payload helpers."""

import base64
import json
import re
from typing import Any, Dict, Optional
from fastapi import HTTPException

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
TASK_ID_REGEX = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ALLOWED_TASK_UPDATE_FIELDS = frozenset({
    "title", "description", "status", "priority", "project", "dueDate", "tags"
})


def validate_email_format(email: str) -> str:
    """Validate and normalize an email address, raising HTTP 400 on invalid input."""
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


def validate_task_id(task_id: str) -> str:
    """Validate custom task IDs against safe alphanumeric/hyphen/underscore format."""
    if not TASK_ID_REGEX.match(task_id):
        raise HTTPException(status_code=400, detail="Invalid task ID format.")
    return task_id


def decode_jwt_payload_unverified(credential: str) -> Optional[Dict[str, Any]]:
    """Decode the JSON claims segment from a JWT credential string."""
    try:
        parts = credential.split(".")
        if len(parts) < 2:
            return None
        payload_b64 = parts[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        decoded_bytes = base64.urlsafe_b64decode(payload_b64)
        data = json.loads(decoded_bytes.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
