"""Shared async Gemini AI and heuristic NLP utilities for task parsing and assistant routing."""

import asyncio
import json
import logging
import os
import re
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from models import AIParseTaskResponse, AIAssistantResponse, AssistantMessage
from .validators import ALLOWED_TASK_UPDATE_FIELDS

logger = logging.getLogger("pulsetask.ai")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")


def heuristic_parse_task(
    text: str,
    current_date_str: Optional[str] = None,
    existing_projects: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Parse a natural-language task utterance into structured fields without an LLM."""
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
            "Engineering": ["code", "deploy", "bug", "fix", "api", "backend", "frontend", "server", "database", "redis", "postgres", "aws", "docker", "test", "ci", "git", "endpoint", "infrastructure", "release"],
        }
        scores: Dict[str, int] = {}
        for cat, keywords in category_keywords.items():
            score = sum(1 for kw in keywords if re.search(rf"\b{kw}", lower_text))
            if re.search(rf"\b{re.escape(cat.lower())}\b", lower_text):
                score += 2
            scores[cat] = score

        best_cat = max(scores, key=lambda c: scores[c])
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
        r"^(?:new\s+task\s*:?\s*|task\s*:?\s*|voice\s+task\s*:?\s*)",
    ]
    for lp in leading_patterns:
        title = re.sub(lp, "", title, flags=re.IGNORECASE).strip()

    trailing_patterns = [
        r"(?:\s+(?:by|due|on)?\s*(?:tomorrow|today|tonight|next\s+week|(?:next|this)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|in\s+\d+\s+days?))",
        r"(?:\s+(?:for|in|under)\s+(?:project|category\s+)?(?:engineering|design|marketing|security|executive|personal)\b|\s+(?:project|category)\s+(?:engineering|design|marketing|security|executive|personal)\b)",
        r"(?:\s+(?:with\s+)?(?:urgent|high|medium|low)\s+priority)",
        r"(?:\s+(?:priority\s+(?:urgent|high|medium|low)|asap|p0|p1|p2))",
    ]
    for tp in trailing_patterns:
        title = re.sub(tp, "", title, flags=re.IGNORECASE).strip()

    title = title.strip(" .,-!?;:")
    if not title:
        title = clean_text[:60]
    title = title[0].upper() + title[1:] if len(title) > 1 else title.upper()

    tags: List[str] = []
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
        "source": "heuristic",
    }


def find_best_matching_task(query: str, tasks: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Find the task whose title best matches the spoken query keywords."""
    if not tasks:
        return None
    stop = {
        "mark", "complete", "completed", "finish", "finished", "done",
        "delete", "remove", "cancel", "task", "the", "my", "as", "with",
        "please", "that", "this", "for", "from",
    }
    q_words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in stop]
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


def heuristic_assistant(
    text: str,
    current_date_str: Optional[str],
    existing_projects: List[str],
    tasks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Handle conversational assistant intents locally when Gemini is unavailable."""
    today_str = current_date_str or datetime.now().strftime("%Y-%m-%d")
    lower = text.strip().lower()

    if re.match(r"^(?:hi|hello|hey|good morning|good afternoon|good evening|how are you|who are you|what can you do)\b", lower):
        open_count = sum(1 for t in tasks if t.get("status") != "completed")
        return {
            "reply": f"Hi! I'm your PulseTask personal assistant. You currently have {open_count} open tasks. You can ask me to add a task, check what's due today, or mark a task as done.",
            "action": "chat",
            "source": "heuristic",
        }

    if re.match(r"^(?:thanks|thank you|bye|goodbye|stop|nothing else|that's all)\b", lower):
        return {
            "reply": "You're welcome! Let me know whenever you need help managing your tasks.",
            "action": "chat",
            "source": "heuristic",
        }

    if re.search(r"\b(?:mark|complete|completed|finish|finished|done with)\b", lower) and not re.search(r"\b(?:add|create|new|remind)\b", lower):
        open_tasks = [t for t in tasks if t.get("status") != "completed"]
        match = find_best_matching_task(lower, open_tasks or tasks)
        if match:
            return {
                "reply": f"Done! I've marked '{match.get('title')}' as completed.",
                "action": "complete_task",
                "targetTaskId": match.get("id"),
                "updates": {"status": "completed"},
                "source": "heuristic",
            }
        return {
            "reply": "I couldn't find an open task matching that name. Could you say the task title again?",
            "action": "chat",
            "source": "heuristic",
        }

    if re.search(r"\b(?:delete|remove|trash|cancel)\b", lower) and not re.search(r"\b(?:add|create|new)\b", lower):
        match = find_best_matching_task(lower, tasks)
        if match:
            return {
                "reply": f"Got it. I've deleted '{match.get('title')}' from your workspace.",
                "action": "delete_task",
                "targetTaskId": match.get("id"),
                "source": "heuristic",
            }
        return {
            "reply": "I couldn't find a task matching that name to delete.",
            "action": "chat",
            "source": "heuristic",
        }

    is_explicit_create = bool(re.search(r"^\s*(?:please\s+)?(?:add|create|remind\s+me|schedule|new\s+task|make\s+a\s+task)\b", lower))
    if not is_explicit_create and re.search(
        r"\b(?:what(?:'s|\s+is|\s+are)?\s+(?:my\s+)?(?:tasks?|schedule|urgent|due)|what\s+tasks|what\s+do\s+i\s+have|list|show|read|check|how\s+many|any\s+tasks|my\s+schedule|summarize|summary|prioritize)\b",
        lower,
    ):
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
                "source": "heuristic",
            }
        top_titles = ", ".join(t.get("title", "Untitled") for t in filtered[:3])
        more = f" plus {len(filtered) - 3} more" if len(filtered) > 3 else ""
        return {
            "reply": f"You have {len(filtered)} {label} tasks: {top_titles}{more}. Would you like to add or complete any of these?",
            "action": "list_tasks",
            "source": "heuristic",
        }

    parsed = heuristic_parse_task(text, current_date_str=today_str, existing_projects=existing_projects)
    return {
        "reply": f"Added '{parsed['title']}' to {parsed['project']} with {parsed['priority']} priority, due {parsed['dueDate']}. Anything else?",
        "action": "create_task",
        "taskData": parsed,
        "source": "heuristic",
    }


def _post_gemini_sync(url: str, payload: Dict[str, Any], api_key: str, timeout: int) -> Dict[str, Any]:
    """Perform a synchronous HTTPS POST to Gemini; invoked via asyncio.to_thread."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


async def call_gemini_parse_task_async(
    text: str,
    api_key: str,
    current_date_str: Optional[str] = None,
    existing_projects: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Call Gemini 1.5 Flash asynchronously to parse a task description."""
    current_date = current_date_str or datetime.now().strftime("%Y-%m-%d")
    projects_str = ", ".join(
        [p for p in (existing_projects or []) if p and p != "All Projects"]
        or ["Engineering", "Design", "Marketing", "Security", "Executive", "Personal"]
    )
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
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    try:
        data = await asyncio.to_thread(_post_gemini_sync, url, payload, api_key, 10)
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
        logger.warning("Gemini API call notice: %s", type(e).__name__)
    return None


async def call_gemini_assistant_async(
    text: str,
    api_key: str,
    current_date_str: Optional[str],
    existing_projects: List[str],
    tasks: List[Dict[str, Any]],
    history: List[AssistantMessage],
) -> Optional[Dict[str, Any]]:
    """Call Gemini 1.5 Flash asynchronously for two-way personal assistant responses."""
    current_date = current_date_str or datetime.now().strftime("%Y-%m-%d")
    projects_str = ", ".join(
        [p for p in existing_projects if p and p != "All Projects"]
        or ["Engineering", "Design", "Marketing", "Security", "Executive", "Personal"]
    )
    compact_tasks = [
        {
            "id": t.get("id"),
            "title": t.get("title"),
            "status": t.get("status"),
            "priority": t.get("priority"),
            "project": t.get("project"),
            "dueDate": t.get("dueDate"),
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
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    try:
        data = await asyncio.to_thread(_post_gemini_sync, url, payload, api_key, 12)
        candidates = data.get("candidates", [])
        if candidates:
            raw_json = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
            result = json.loads(raw_json)
            if isinstance(result, dict):
                result["source"] = "gemini"
                if isinstance(result.get("updates"), dict):
                    result["updates"] = {
                        k: v for k, v in result["updates"].items() if k in ALLOWED_TASK_UPDATE_FIELDS
                    }
                return AIAssistantResponse(**result).model_dump()
    except Exception as e:
        logger.warning("Gemini assistant API notice: %s", type(e).__name__)
    return None
