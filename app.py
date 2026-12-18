from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from llm_agent import MeetFlowAgent
from utils import get_logger, validate_config
from supabase_client import create_supabase_client
from reminder_store import (
    parse_deadline_to_iso,
    parse_iso_datetime,
    get_user_reminders,
    upsert_reminder,
    delete_reminder_for_task,
    dismiss_reminder,
    get_due_notifications,
    get_pending_email_reminders,
    mark_email_sent,
    mark_email_failed,
)
from email_service import (
    is_email_configured,
    send_deadline_reminder_email,
    send_email,
)
import os
import threading
import time
import functools

# Initialize logger
logger = get_logger(__name__)

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev_key_123")
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB limit
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = bool(os.getenv("VERCEL"))

# Validate Groq Config
try:
    validate_config()
except ValueError as e:
    logger.error(str(e))

# Initialize AI Agent lazily/safely
agent = None
try:
    agent = MeetFlowAgent()
except ValueError as e:
    logger.error(f"AI Agent initialization deferred: {e}")


def get_agent() -> MeetFlowAgent:
    global agent
    if agent is None:
        agent = MeetFlowAgent()
    return agent


def _is_api_request() -> bool:
    return (
        request.path.startswith(('/upload_notes', '/save_tasks', '/delete_task', '/api/'))
        or request.is_json
        or 'application/json' in request.headers.get('Accept', '')
    )


# --- Auth Decorator ---
def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            if _is_api_request():
                return jsonify({
                    "error": "Session expired. Please sign in again.",
                    "redirect": url_for('home')
                }), 401
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return decorated_function


# --- Routes ---

@app.route('/')
def home():
    if 'user' in session:
        return redirect(url_for('dashboard'))
    active_panel = request.args.get('panel', 'login')
    if active_panel not in ('login', 'register'):
        active_panel = 'login'
    return render_template('index.html', active_panel=active_panel)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        email = (data.get('email') or '').strip()
        password = data.get('password') or ''

        if not email or not password:
            return jsonify({"success": False, "error": "Email and password are required."}), 400

        try:
            client = create_supabase_client()
            res = client.auth.sign_in_with_password({"email": email, "password": password})
            if not res.user or not res.session:
                return jsonify({"success": False, "error": "Invalid credentials."}), 401

            session['user'] = {
                "id": res.user.id,
                "email": res.user.email,
                "access_token": res.session.access_token,
                "refresh_token": res.session.refresh_token,
            }
            return jsonify({"success": True, "redirect": url_for('dashboard')})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 401

    return redirect(url_for('home'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        email = (data.get('email') or '').strip()
        password = data.get('password') or ''

        if not email or not password:
            return jsonify({"success": False, "error": "Email and password are required."}), 400

        try:
            client = create_supabase_client()
            res = client.auth.sign_up({"email": email, "password": password})
            # If email confirmation is disabled, Supabase returns a session immediately
            if res.session and res.user:
                session['user'] = {
                    "id": res.user.id,
                    "email": res.user.email,
                    "access_token": res.session.access_token,
                    "refresh_token": res.session.refresh_token,
                }
                return jsonify({"success": True, "redirect": url_for('dashboard')})
            if res.user and getattr(res.user, "identities", None) == []:
                return jsonify({"success": False, "error": "An account with this email already exists. Please sign in."}), 400
            return jsonify({"success": True, "message": "Account created! Please check your email to confirm, then sign in."})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 400

    return redirect(url_for('home', panel='register'))


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))


def get_authed_client():
    """Returns a fresh Supabase client authenticated with the current user's JWT."""
    token = session['user'].get('access_token')
    return create_supabase_client(access_token=token)


@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html', user=session['user'])


@app.route('/history')
@login_required
def history():
    user_id = session['user']['id']
    try:
        db = get_authed_client()
        # Fetch all tasks for the user, ordered by date descending
        res = db.table('action_plans').select("*").eq('user_id', user_id).order('created_at', desc=True).execute()
        plans = res.data or []
        reminders_by_task = {
            str(r.get('task_id')): r
            for r in get_user_reminders(user_id)
            if r.get('task_id') is not None
        }

        # Group tasks by date (YYYY-MM-DD)
        grouped_plans = {}
        for plan in plans:
            plan_id = str(plan.get('id'))
            reminder = reminders_by_task.get(plan_id)
            if reminder:
                plan['notify_24h'] = bool(reminder.get('notify_24h'))
                plan['deadline_at'] = reminder.get('deadline_at') or ''
            else:
                plan['notify_24h'] = bool(plan.get('notify_24h', False))
                raw_dl_at = plan.get('deadline_at')
                if raw_dl_at:
                    dt = parse_iso_datetime(raw_dl_at)
                    plan['deadline_at'] = dt.strftime("%Y-%m-%dT%H:%M") if dt else ''
                else:
                    plan['deadline_at'] = parse_deadline_to_iso(plan.get('deadline'))

            created_at = plan.get('created_at')
            if not created_at or len(created_at) < 10:
                date_key = "Unknown Date"
            else:
                date_key = created_at[:10]

            if date_key not in grouped_plans:
                grouped_plans[date_key] = []
            grouped_plans[date_key].append(plan)

        # Get sorted dates (latest first)
        sorted_dates = sorted(grouped_plans.keys(), reverse=True)

        return render_template('history.html',
                               grouped_plans=grouped_plans,
                               sorted_dates=sorted_dates,
                               user=session['user'],
                               total_tasks=len(plans))
    except Exception as e:
        logger.error(f"History fetch error: {str(e)}")
        return render_template('history.html', grouped_plans={}, sorted_dates=[], error=str(e), user=session['user'], total_tasks=0)


def calculate_confidence(task_obj):
    """
    Calculate confidence based on hybrid logic:
    - Base: 0.6
    - Clearly identified (non-empty): +0.1
    - Deadline detected: +0.1
    - Assignee detected (not 'Team'): +0.1
    - Priority High/Urgent: +0.1
    - AI Refinement: + (value from LLM, 0.0 to 0.1)
    """
    score = 0.6

    if task_obj.get('task'):
        score += 0.1

    deadline = (task_obj.get('deadline') or '').lower()
    if deadline and 'no deadline' not in deadline:
        score += 0.1

    assignee = (task_obj.get('assignee') or '').lower()
    if assignee and assignee != 'team':
        score += 0.1

    priority = (task_obj.get('priority') or '').lower()
    if priority == 'high':
        score += 0.1

    # AI Refinement (from updated LLM prompt)
    ai_refinement = task_obj.get('ai_confidence_refinement')
    if ai_refinement is not None:
        try:
            score += max(0.0, min(0.1, float(ai_refinement)))
        except (ValueError, TypeError):
            pass

    return min(1.0, round(score, 2))


@app.route('/upload_notes', methods=['POST'])
@login_required
def upload_notes():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400

    file = request.files['file']
    if not file.filename or not file.filename.lower().endswith('.txt'):
        return jsonify({"error": "Invalid file. Please upload a .txt file"}), 400

    start_time = time.time()

    try:
        notes_text = file.read().decode('utf-8', errors='ignore')

        if not notes_text.strip():
            return jsonify({"error": "File is empty"}), 400

        # Process via AI Agent
        result = get_agent().process_notes(notes_text)
        if result.get("error"):
            return jsonify({"error": result["error"]}), 502

        tasks = result.get('tasks', [])

        # Calculate confidence and auto-parsed completion timestamp for each task
        for t in tasks:
            t['confidence'] = calculate_confidence(t)
            t['deadline_at'] = parse_deadline_to_iso(t.get('deadline'))
            t['notify_24h'] = False

        # Overall Confidence calculation (Average of all tasks)
        if tasks:
            total_confidence = sum(t['confidence'] for t in tasks)
            result['confidence_score'] = int((total_confidence / len(tasks)) * 100)
        else:
            result['confidence_score'] = 0

        result['processing_time'] = round(time.time() - start_time, 2)

        return jsonify(result)

    except Exception as e:
        logger.error(f"Processing error: {str(e)}")
        return jsonify({"error": str(e)}), 500


@app.route('/save_tasks', methods=['POST'])
@login_required
def save_tasks():
    user_id = session['user']['id']
    payload = request.get_json(silent=True) or {}
    tasks = payload.get('tasks', [])

    if not isinstance(tasks, list) or not tasks:
        return jsonify({"error": "No tasks to save"}), 400

    prepared_tasks = []
    reminder_inputs = []
    for t in tasks:
        if not isinstance(t, dict) or not t.get('task'):
            continue
        deadline_str = t.get('deadline') or "No deadline"
        deadline_at = (t.get('deadline_at') or '').strip()
        notify_24h = bool(t.get('notify_24h', False))

        if notify_24h and not parse_iso_datetime(deadline_at):
            deadline_at = parse_deadline_to_iso(deadline_str)

        base_row = {
            "user_id": user_id,
            "task": t.get('task'),
            "assignee": t.get('assignee') or "Team",
            "deadline": deadline_str,
            "priority": t.get('priority') or "Low",
            "confidence": float(t.get('confidence') if t.get('confidence') is not None else 0.0)
        }
        prepared_tasks.append(base_row)
        reminder_inputs.append({
            "task": base_row["task"],
            "assignee": base_row["assignee"],
            "deadline": base_row["deadline"],
            "priority": base_row["priority"],
            "deadline_at": deadline_at,
            "notify_24h": notify_24h,
        })

    if not prepared_tasks:
        return jsonify({"error": "No valid tasks to save"}), 400

    try:
        db = get_authed_client()
        extended_tasks = [
            {
                **row,
                "deadline_at": rem["deadline_at"] or None,
                "notify_24h": rem["notify_24h"],
            }
            for row, rem in zip(prepared_tasks, reminder_inputs)
        ]
        try:
            res = db.table('action_plans').insert(extended_tasks).execute()
        except Exception as schema_err:
            err_msg = str(schema_err).lower()
            if "deadline_at" in err_msg or "notify_24h" in err_msg or "pgrst204" in err_msg:
                res = db.table('action_plans').insert(prepared_tasks).execute()
            else:
                raise

        inserted_rows = res.data or []
        user_email = session['user'].get('email', '')
        for idx, rem in enumerate(reminder_inputs):
            if rem["notify_24h"] and parse_iso_datetime(rem["deadline_at"]):
                row_id = inserted_rows[idx].get("id") if idx < len(inserted_rows) else None
                upsert_reminder(
                    user_id=user_id,
                    task_id=str(row_id) if row_id is not None else None,
                    task=rem["task"],
                    assignee=rem["assignee"],
                    deadline=rem["deadline"],
                    priority=rem["priority"],
                    deadline_at=rem["deadline_at"],
                    notify_24h=True,
                    user_email=user_email,
                )

        if is_email_configured():
            process_pending_email_notifications()

        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"DB insert error: {str(e)}")
        return jsonify({"error": str(e)}), 500


@app.route('/delete_task/<task_id>', methods=['DELETE'])
@login_required
def delete_task(task_id):
    user_id = session['user']['id']
    try:
        db = get_authed_client()
        # Use task_id as string/id directly to support both bigint and uuid
        db.table('action_plans').delete().eq('id', task_id).eq('user_id', user_id).execute()
        delete_reminder_for_task(user_id, task_id)
        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Delete error: {str(e)}")
        return jsonify({"error": str(e)}), 500


def process_pending_email_notifications() -> int:
    """Send emails for all reminders within 24h of deadline that haven't been emailed yet."""
    if not is_email_configured():
        return 0
    sent_count = 0
    for rem in get_pending_email_reminders():
        ok, err = send_deadline_reminder_email(rem)
        if ok:
            mark_email_sent(rem["user_id"], rem["id"])
            sent_count += 1
        else:
            mark_email_failed(rem["user_id"], rem["id"], err or "Unknown SMTP error")
    return sent_count


_SCHEDULER_STARTED = False
_SCHEDULER_LOCK = threading.Lock()


def start_email_scheduler():
    """Start background thread to dispatch 24h deadline emails automatically."""
    global _SCHEDULER_STARTED
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True

    def _loop():
        while True:
            try:
                process_pending_email_notifications()
            except Exception as e:
                logger.error(f"Email scheduler loop error: {e}")
            time.sleep(30)

    t = threading.Thread(target=_loop, daemon=True, name="meetflow-email-scheduler")
    t.start()


@app.route('/api/notifications', methods=['GET'])
@login_required
def get_notifications():
    user_id = session['user']['id']
    user_email = session['user'].get('email', '')
    if is_email_configured():
        process_pending_email_notifications()
    due = get_due_notifications(user_id)
    all_reminders = [r for r in get_user_reminders(user_id) if r.get('notify_24h') and not r.get('dismissed')]
    return jsonify({
        "notifications": due,
        "due_count": len(due),
        "active_count": len(all_reminders),
        "email_configured": is_email_configured(),
        "user_email": user_email,
    })


@app.route('/api/reminders', methods=['POST'])
@login_required
def save_reminder():
    user_id = session['user']['id']
    user_email = session['user'].get('email', '')
    payload = request.get_json(silent=True) or {}
    task_id = payload.get('task_id')
    task = (payload.get('task') or '').strip()
    assignee = (payload.get('assignee') or 'Team').strip() or 'Team'
    deadline = (payload.get('deadline') or '').strip()
    priority = (payload.get('priority') or 'Low').strip() or 'Low'
    deadline_at = (payload.get('deadline_at') or '').strip()
    notify_24h = bool(payload.get('notify_24h', True))

    if not task:
        return jsonify({"error": "Task is required."}), 400

    if notify_24h and not parse_iso_datetime(deadline_at):
        return jsonify({"error": "Please select a valid deadline date & time for the 24-hour notification."}), 400

    record = upsert_reminder(
        user_id=user_id,
        task_id=str(task_id) if task_id is not None else None,
        task=task,
        assignee=assignee,
        deadline=deadline,
        priority=priority,
        deadline_at=deadline_at,
        notify_24h=notify_24h,
        user_email=user_email,
    )

    if task_id is not None:
        try:
            db = get_authed_client()
            db.table('action_plans').update({
                "deadline_at": deadline_at or None,
                "notify_24h": notify_24h,
            }).eq('id', task_id).eq('user_id', user_id).execute()
        except Exception as e:
            logger.debug(f"Optional Supabase reminder sync skipped: {e}")

    if notify_24h and is_email_configured():
        process_pending_email_notifications()

    return jsonify({"success": True, "reminder": record, "email_configured": is_email_configured()})


@app.route('/api/notifications/test-email', methods=['POST'])
@login_required
def send_test_notification_email():
    user_email = (session['user'].get('email') or '').strip()
    if not user_email:
        return jsonify({"success": False, "error": "No email found in current session."}), 400
    ok, err = send_email(
        to_email=user_email,
        subject="[MeetFlow AI] Test 24h Deadline Notification",
        text_body=(
            "This is a test email from MeetFlow AI.\n\n"
            "Your account is configured to receive 24-hour deadline notifications at this email address."
        ),
    )
    if not ok:
        return jsonify({"success": False, "error": err}), 400
    return jsonify({"success": True, "message": f"Test email sent to {user_email}."})


@app.route('/api/notifications/<reminder_id>/dismiss', methods=['POST'])
@login_required
def dismiss_user_notification(reminder_id):
    user_id = session['user']['id']
    ok = dismiss_reminder(user_id, reminder_id)
    if not ok:
        return jsonify({"error": "Reminder not found."}), 404
    return jsonify({"success": True})


@app.route('/api/cron/check-reminders', methods=['GET'])
def cron_check_reminders():
    """Vercel Cron endpoint to dispatch pending 24h deadline reminder emails."""
    cron_secret = os.getenv("CRON_SECRET")
    if cron_secret:
        auth_header = request.headers.get("Authorization", "")
        if auth_header != f"Bearer {cron_secret}":
            return jsonify({"error": "Unauthorized"}), 401
    sent_count = process_pending_email_notifications()
    return jsonify({"success": True, "emails_sent": sent_count})


if __name__ == '__main__':
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        start_email_scheduler()
    app.run(debug=True, port=5000)
