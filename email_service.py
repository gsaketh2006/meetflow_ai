import html
import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Dict, Optional, Tuple

from utils import get_logger

logger = get_logger(__name__)


def get_smtp_config() -> Dict[str, Any]:
    """Read SMTP configuration from environment variables."""
    host = (os.getenv("SMTP_HOST") or "").strip()
    user = (os.getenv("SMTP_USER") or "").strip()
    password = (os.getenv("SMTP_PASSWORD") or "").strip()
    port_raw = (os.getenv("SMTP_PORT") or "587").strip()
    sender = (os.getenv("SMTP_FROM") or user).strip()
    use_tls = (os.getenv("SMTP_USE_TLS") or "true").strip().lower() in ("1", "true", "yes", "on")

    try:
        port = int(port_raw)
    except ValueError:
        port = 587

    configured = bool(host and user and password)
    return {
        "configured": configured,
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "sender": sender,
        "use_tls": use_tls,
    }


def is_email_configured() -> bool:
    return get_smtp_config()["configured"]


def send_email(to_email: str, subject: str, text_body: str, html_body: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Send an email via configured SMTP server. Returns (success, error_message)."""
    cfg = get_smtp_config()
    if not cfg["configured"]:
        return False, "SMTP is not configured. Set SMTP_HOST, SMTP_USER, and SMTP_PASSWORD in .env."

    if not to_email or "@" not in to_email:
        return False, "Invalid recipient email address."

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["sender"]
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    try:
        if cfg["port"] == 465:
            with smtplib.SMTP_SSL(cfg["host"], cfg["port"], context=context, timeout=15) as server:
                server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=15) as server:
                if cfg["use_tls"]:
                    server.starttls(context=context)
                server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        logger.info(f"Sent email notification to {to_email}: {subject}")
        return True, None
    except Exception as e:
        logger.error(f"Failed to send email to {to_email}: {e}")
        return False, str(e)


def send_deadline_reminder_email(reminder: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Format and send a 24-hour deadline reminder email for a task."""
    to_email = (reminder.get("user_email") or "").strip()
    task = reminder.get("task") or "Untitled Task"
    assignee = reminder.get("assignee") or "Team"
    priority = reminder.get("priority") or "Low"
    deadline_at = reminder.get("deadline_at") or reminder.get("deadline") or "Upcoming"
    status = reminder.get("status") or "due_soon"
    safe_task = html.escape(str(task))
    safe_assignee = html.escape(str(assignee))
    safe_priority = html.escape(str(priority))
    safe_deadline = html.escape(str(deadline_at))

    if status == "overdue":
        subject = f"[MeetFlow AI] Overdue Task Reminder: {task}"
        headline = "Deadline Passed / Action Required"
    else:
        subject = f"[MeetFlow AI] 24h Deadline Reminder: {task}"
        headline = "Your task deadline is within 24 hours"

    text_body = (
        f"MeetFlow AI — Deadline Notification\n\n"
        f"{headline}\n\n"
        f"Task: {task}\n"
        f"Assignee: {assignee}\n"
        f"Priority: {priority}\n"
        f"Completion Deadline: {deadline_at}\n\n"
        f"Please log in to MeetFlow AI to review or manage your action plan."
    )

    html_body = f"""
    <div style="font-family: 'Segoe UI', Arial, sans-serif; max-width: 560px; margin: 0 auto; background: #0f172a; color: #f8fafc; padding: 24px; border-radius: 16px; border: 1px solid #334155;">
      <h2 style="margin: 0 0 8px; color: #818cf8;">MeetFlow AI · 24h Deadline Alert</h2>
      <p style="margin: 0 0 18px; color: #cbd5e1; font-size: 14px;">{headline}</p>
      <div style="background: #1e293b; padding: 16px; border-radius: 12px; border-left: 4px solid #f59e0b;">
        <p style="margin: 0 0 8px; font-size: 16px; font-weight: 700; color: #ffffff;">{safe_task}</p>
        <p style="margin: 4px 0; font-size: 13px; color: #cbd5e1;"><strong>Assignee:</strong> {safe_assignee}</p>
        <p style="margin: 4px 0; font-size: 13px; color: #cbd5e1;"><strong>Priority:</strong> {safe_priority}</p>
        <p style="margin: 4px 0; font-size: 13px; color: #fbbf24;"><strong>Completion Time:</strong> {safe_deadline}</p>
      </div>
      <p style="margin: 18px 0 0; font-size: 12px; color: #94a3b8;">
        You received this email because 24-hour deadline notifications are enabled for this task.
      </p>
    </div>
    """

    return send_email(to_email, subject, text_body, html_body)
