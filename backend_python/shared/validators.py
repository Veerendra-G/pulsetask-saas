"""Shared input validation and server-side OAuth token verification helpers."""

import json
import re
import urllib.parse
import urllib.request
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
            detail="Invalid email format. Please provide a complete email address (e.g. name@gmail.com).",
        )
    domain_part = cleaned.split("@")[1]
    if "." not in domain_part or len(domain_part.split(".")[-1]) < 2:
        raise HTTPException(
            status_code=400,
            detail="Invalid email domain. Please enter a valid email address with a domain extension (e.g. name@gmail.com).",
        )
    return cleaned


def validate_task_id(task_id: str) -> str:
    """Validate custom task IDs against safe alphanumeric/hyphen/underscore format."""
    if not TASK_ID_REGEX.match(task_id):
        raise HTTPException(status_code=400, detail="Invalid task ID format.")
    return task_id


def verify_google_id_token(id_token: str) -> Optional[Dict[str, Any]]:
    """Verify a Google ID token server-side via Google's tokeninfo endpoint."""
    if not id_token or len(id_token) < 20:
        return None
    try:
        url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": id_token})
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        if str(info.get("email_verified", "")).lower() != "true":
            return None
        email = (info.get("email") or "").strip().lower()
        if not email:
            return None
        return {
            "email": email,
            "name": (info.get("name") or info.get("given_name") or "").strip(),
            "picture": info.get("picture"),
        }
    except Exception:
        return None


def verify_clerk_session(session_id: str, clerk_secret_key: str) -> Optional[Dict[str, Any]]:
    """Verify an active Clerk session via Clerk's Backend API and return the verified user's email."""
    if not session_id or not clerk_secret_key or not re.match(r"^sess_[A-Za-z0-9_-]+$", session_id):
        return None
    headers = {
        "Authorization": f"Bearer {clerk_secret_key}",
        "Accept": "application/json",
        "User-Agent": "PulseTask-Backend/2.0",
    }
    try:
        sess_req = urllib.request.Request(f"https://api.clerk.com/v1/sessions/{session_id}", headers=headers)
        with urllib.request.urlopen(sess_req, timeout=8) as resp:
            sess = json.loads(resp.read().decode("utf-8"))
        if sess.get("status") != "active" or not sess.get("user_id"):
            return None

        user_req = urllib.request.Request(f"https://api.clerk.com/v1/users/{sess['user_id']}", headers=headers)
        with urllib.request.urlopen(user_req, timeout=8) as resp:
            user = json.loads(resp.read().decode("utf-8"))

        primary_id = user.get("primary_email_address_id")
        email_objs = user.get("email_addresses") or []
        email = ""
        for obj in email_objs:
            if obj.get("id") == primary_id:
                email = (obj.get("email_address") or "").strip().lower()
                break
        if not email and email_objs:
            email = (email_objs[0].get("email_address") or "").strip().lower()
        if not email:
            return None

        full_name = " ".join(p for p in [user.get("first_name"), user.get("last_name")] if p).strip()
        return {
            "email": email,
            "name": full_name,
            "picture": user.get("image_url"),
        }
    except Exception:
        return None
