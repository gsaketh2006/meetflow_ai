import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
import dateparser

from utils import get_logger

logger = get_logger(__name__)

def _resolve_data_dir() -> str:
    if os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        return os.path.join(tempfile.gettempdir(), "meetflow_data")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


DATA_DIR = _resolve_data_dir()
REMINDERS_FILE = os.path.join(DATA_DIR, "reminders.json")
_LOCK = threading.Lock()


def parse_deadline_to_iso(deadline_text: Optional[str], base_time: Optional[datetime] = None) -> str:
    """
    Parse a natural-language deadline string into local ISO format 'YYYY-MM-DDTHH:MM'.
    Returns '' if no valid date/time can be parsed.
    """
    if not deadline_text:
        return ""

    text = str(deadline_text).strip()
    lowered = text.lower()
    if not text or any(skip in lowered for skip in ("no deadline", "asap", "immediate", "tbd", "none")):
        return ""

    now = base_time or datetime.now()
    parsed = dateparser.parse(
        text,
        settings={
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": now,
        },
    )
    if not parsed:
        return ""

    # If dateparser produced midnight and no explicit midnight/time was mentioned,
    # default completion time to 17:00 (end of workday).
    has_explicit_time = any(tok in lowered for tok in (":", "am", "pm", "noon", "midnight", "00:00"))
    if parsed.hour == 0 and parsed.minute == 0 and not has_explicit_time:
        parsed = parsed.replace(hour=17, minute=0, second=0, microsecond=0)
    else:
        parsed = parsed.replace(second=0, microsecond=0)

    return parsed.strftime("%Y-%m-%dT%H:%M")


def parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    """Parse 'YYYY-MM-DDTHH:MM' or full ISO datetime string into naive local datetime."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        cleaned = raw.replace("Z", "")
        if "+" in cleaned:
            cleaned = cleaned.split("+", 1)[0]
        dt = datetime.fromisoformat(cleaned)
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _read_store() -> Dict[str, List[Dict[str, Any]]]:
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(REMINDERS_FILE):
        return {}
    try:
        with open(REMINDERS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Failed to read reminders store: {e}")
        return {}


def _write_store(data: Dict[str, List[Dict[str, Any]]]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp_path = f"{REMINDERS_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, REMINDERS_FILE)


def get_user_reminders(user_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        store = _read_store()
        return list(store.get(user_id, []))


def upsert_reminder(
    user_id: str,
    task: str,
    deadline_at: str,
    notify_24h: bool = True,
    task_id: Optional[str] = None,
    assignee: str = "Team",
    deadline: str = "",
    priority: str = "Low",
    user_email: str = "",
) -> Dict[str, Any]:
    """Create or update a 24h deadline reminder for a user's task."""
    with _LOCK:
        store = _read_store()
        items = store.get(user_id, [])

        existing = None
        if task_id:
            for item in items:
                if str(item.get("task_id")) == str(task_id):
                    existing = item
                    break

        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        if existing:
            prev_deadline_at = existing.get("deadline_at")
            prev_notify = bool(existing.get("notify_24h"))
            existing.update({
                "task": task,
                "assignee": assignee or "Team",
                "deadline": deadline or existing.get("deadline") or "",
                "priority": priority or "Low",
                "deadline_at": deadline_at,
                "notify_24h": bool(notify_24h),
                "user_email": user_email or existing.get("user_email") or "",
                "updated_at": now_iso,
            })
            # Reset delivery state if deadline changed or reminder was re-enabled
            if prev_deadline_at != deadline_at or (notify_24h and not prev_notify):
                existing["dismissed"] = False
                existing["email_sent"] = False
                existing["email_sent_at"] = None
                existing["email_error"] = None
            record = existing
        else:
            record = {
                "id": uuid.uuid4().hex,
                "task_id": str(task_id) if task_id else None,
                "user_email": user_email or "",
                "task": task,
                "assignee": assignee or "Team",
                "deadline": deadline or "",
                "priority": priority or "Low",
                "deadline_at": deadline_at,
                "notify_24h": bool(notify_24h),
                "dismissed": False,
                "email_sent": False,
                "email_sent_at": None,
                "email_error": None,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            items.append(record)

        store[user_id] = items
        _write_store(store)
        return dict(record)


def delete_reminder_for_task(user_id: str, task_id: str) -> None:
    with _LOCK:
        store = _read_store()
        items = store.get(user_id, [])
        filtered = [
            item for item in items
            if str(item.get("task_id")) != str(task_id) and str(item.get("id")) != str(task_id)
        ]
        if len(filtered) != len(items):
            store[user_id] = filtered
            _write_store(store)


def dismiss_reminder(user_id: str, reminder_id: str) -> bool:
    with _LOCK:
        store = _read_store()
        items = store.get(user_id, [])
        for item in items:
            if str(item.get("id")) == str(reminder_id) or str(item.get("task_id")) == str(reminder_id):
                item["dismissed"] = True
                item["updated_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                store[user_id] = items
                _write_store(store)
                return True
        return False


def get_due_notifications(user_id: str, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """
    Return all active reminders whose trigger time (deadline_at - 24 hours) has been reached
    and have not been dismissed.
    """
    current_time = now or datetime.now()
    reminders = get_user_reminders(user_id)
    due: List[Dict[str, Any]] = []

    for item in reminders:
        if not item.get("notify_24h") or item.get("dismissed"):
            continue
        deadline_dt = parse_iso_datetime(item.get("deadline_at"))
        if not deadline_dt:
            continue

        notify_at = deadline_dt - timedelta(hours=24)
        if current_time >= notify_at:
            remaining = deadline_dt - current_time
            remaining_seconds = int(remaining.total_seconds())
            status = "overdue" if remaining_seconds < 0 else "due_soon"
            due.append({
                **item,
                "notify_at": notify_at.strftime("%Y-%m-%dT%H:%M"),
                "remaining_seconds": remaining_seconds,
                "status": status,
            })

    due.sort(key=lambda x: x.get("deadline_at") or "")
    return due


def get_pending_email_reminders(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Return reminders across all users that are due for their 24h email notification."""
    current_time = now or datetime.now()
    pending: List[Dict[str, Any]] = []
    with _LOCK:
        store = _read_store()
        for uid, items in store.items():
            for item in items:
                if not item.get("notify_24h") or item.get("dismissed") or item.get("email_sent"):
                    continue
                if not (item.get("user_email") or "").strip():
                    continue
                deadline_dt = parse_iso_datetime(item.get("deadline_at"))
                if not deadline_dt:
                    continue
                notify_at = deadline_dt - timedelta(hours=24)
                if current_time >= notify_at:
                    remaining_seconds = int((deadline_dt - current_time).total_seconds())
                    pending.append({
                        **item,
                        "user_id": uid,
                        "status": "overdue" if remaining_seconds < 0 else "due_soon",
                    })
    return pending


def mark_email_sent(user_id: str, reminder_id: str) -> None:
    with _LOCK:
        store = _read_store()
        items = store.get(user_id, [])
        for item in items:
            if str(item.get("id")) == str(reminder_id):
                item["email_sent"] = True
                item["email_sent_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                item["email_error"] = None
                store[user_id] = items
                _write_store(store)
                return


def mark_email_failed(user_id: str, reminder_id: str, error: str) -> None:
    with _LOCK:
        store = _read_store()
        items = store.get(user_id, [])
        for item in items:
            if str(item.get("id")) == str(reminder_id):
                item["email_error"] = error
                store[user_id] = items
                _write_store(store)
                return
