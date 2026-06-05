"""Kanban board app with Google Calendar, Drive, and Slack integrations."""

import io
import json
import os
import sqlite3
from datetime import datetime, timedelta

import requests
from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

load_dotenv()

app = Flask(__name__)

DB_PATH = os.path.join(os.path.dirname(__file__), "kanban.db")
SERVICE_ACCOUNT_FILE = os.path.join(os.path.dirname(__file__), "service_account.json")

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive",
]

CALENDAR_ID = os.getenv("GOOGLE_CALENDAR_ID", "primary")
DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "")
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")


# ── Database ─────────────────────────────────────────────────────────────────

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db:
        db.close()


def init_db():
    with sqlite3.connect(DB_PATH) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                title            TEXT    NOT NULL,
                description      TEXT    DEFAULT '',
                status           TEXT    NOT NULL DEFAULT 'TODO',
                priority         TEXT    DEFAULT 'MEDIUM',
                color            TEXT    DEFAULT '#6366f1',
                deadline         TEXT,
                estimate_hours   REAL,
                position         INTEGER DEFAULT 0,
                calendar_event_id TEXT,
                created_at       TEXT    DEFAULT CURRENT_TIMESTAMP,
                updated_at       TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS task_files (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id       INTEGER NOT NULL,
                filename      TEXT    NOT NULL,
                drive_file_id TEXT,
                drive_url     TEXT,
                created_at    TEXT    DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
        """)


# ── Google helpers ────────────────────────────────────────────────────────────

def _google_creds():
    return service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=GOOGLE_SCOPES
    )


def create_calendar_event(task: dict):
    """Create a Google Calendar event for the task; return event id or None."""
    try:
        creds = _google_creds()
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)

        deadline = task.get("deadline")
        if deadline:
            start_dt = datetime.fromisoformat(deadline)
        else:
            start_dt = datetime.utcnow() + timedelta(days=1)

        estimate = task.get("estimate_hours") or 1
        end_dt = start_dt + timedelta(hours=estimate)

        event = {
            "summary": f"[Kanban] {task['title']}",
            "description": task.get("description", ""),
            "start": {"dateTime": start_dt.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": "UTC"},
            "colorId": _priority_to_color_id(task.get("priority", "MEDIUM")),
        }
        result = service.events().insert(calendarId=CALENDAR_ID, body=event).execute()
        return result.get("id")
    except Exception as exc:
        app.logger.warning("Calendar event creation failed: %s", exc)
        return None


def _priority_to_color_id(priority: str) -> str:
    return {"LOW": "2", "MEDIUM": "5", "HIGH": "6", "URGENT": "11"}.get(priority, "5")


def upload_to_drive(file_bytes: bytes, filename: str, mimetype: str):
    """Upload file to Drive; return (file_id, view_url)."""
    creds = _google_creds()
    service = build("drive", "v3", credentials=creds, cache_discovery=False)

    metadata: dict = {"name": filename}
    if DRIVE_FOLDER_ID:
        metadata["parents"] = [DRIVE_FOLDER_ID]

    media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype=mimetype, resumable=False)
    file_obj = service.files().create(
        body=metadata, media_body=media, fields="id"
    ).execute()
    file_id = file_obj["id"]

    # Make publicly readable so the link works without login
    service.permissions().create(
        fileId=file_id,
        body={"type": "anyone", "role": "reader"},
    ).execute()

    view_url = f"https://drive.google.com/file/d/{file_id}/view"
    return file_id, view_url


# ── Slack ─────────────────────────────────────────────────────────────────────

STATUS_EMOJI = {"TODO": "📋", "DOING": "⚡", "DONE": "✅"}
PRIORITY_EMOJI = {"LOW": "🟢", "MEDIUM": "🔵", "HIGH": "🟠", "URGENT": "🔴"}


def notify_slack(task: dict, old_status: str, new_status: str):
    if not SLACK_WEBHOOK_URL:
        return
    try:
        priority = task.get("priority", "MEDIUM")
        title = task.get("title", "Untitled")
        msg = {
            "text": f"{STATUS_EMOJI.get(new_status, '📌')} *Task status changed*",
            "attachments": [
                {
                    "color": task.get("color", "#6366f1"),
                    "fields": [
                        {"title": "Task", "value": title, "short": True},
                        {
                            "title": "Status",
                            "value": f"{STATUS_EMOJI.get(old_status,'')} {old_status} → {STATUS_EMOJI.get(new_status,'')} {new_status}",
                            "short": True,
                        },
                        {
                            "title": "Priority",
                            "value": f"{PRIORITY_EMOJI.get(priority,'')} {priority}",
                            "short": True,
                        },
                    ],
                    "footer": "Kanban Board",
                    "ts": int(datetime.utcnow().timestamp()),
                }
            ],
        }
        requests.post(SLACK_WEBHOOK_URL, json=msg, timeout=5)
    except Exception as exc:
        app.logger.warning("Slack notification failed: %s", exc)


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return render_template("kanban.html")


@app.get("/api/tasks")
def list_tasks():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM tasks ORDER BY status, position, created_at"
    ).fetchall()
    tasks = []
    for row in rows:
        t = dict(row)
        files = db.execute(
            "SELECT * FROM task_files WHERE task_id = ?", (t["id"],)
        ).fetchall()
        t["files"] = [dict(f) for f in files]
        tasks.append(t)
    return jsonify(tasks)


@app.post("/api/tasks")
def create_task():
    data = request.json or {}
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Title is required"}), 400

    db = get_db()
    # Determine position (end of TODO column)
    max_pos = db.execute(
        "SELECT COALESCE(MAX(position),0) FROM tasks WHERE status='TODO'"
    ).fetchone()[0]

    cursor = db.execute(
        """INSERT INTO tasks (title, description, status, priority, color,
                              deadline, estimate_hours, position)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            title,
            data.get("description", ""),
            "TODO",
            data.get("priority", "MEDIUM"),
            data.get("color", "#6366f1"),
            data.get("deadline"),
            data.get("estimate_hours"),
            max_pos + 1,
        ),
    )
    task_id = cursor.lastrowid

    task = dict(
        db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    )

    # Google Calendar (non-blocking)
    event_id = create_calendar_event(task)
    if event_id:
        db.execute(
            "UPDATE tasks SET calendar_event_id=? WHERE id=?", (event_id, task_id)
        )
        task["calendar_event_id"] = event_id

    db.commit()
    task["files"] = []
    return jsonify(task), 201


@app.put("/api/tasks/<int:task_id>")
def update_task(task_id):
    db = get_db()
    existing = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not existing:
        return jsonify({"error": "Not found"}), 404

    data = request.json or {}
    old_status = existing["status"]
    new_status = data.get("status", old_status)

    db.execute(
        """UPDATE tasks SET title=?, description=?, status=?, priority=?,
                color=?, deadline=?, estimate_hours=?, position=?,
                updated_at=CURRENT_TIMESTAMP
           WHERE id=?""",
        (
            data.get("title", existing["title"]),
            data.get("description", existing["description"]),
            new_status,
            data.get("priority", existing["priority"]),
            data.get("color", existing["color"]),
            data.get("deadline", existing["deadline"]),
            data.get("estimate_hours", existing["estimate_hours"]),
            data.get("position", existing["position"]),
            task_id,
        ),
    )
    db.commit()

    task = dict(db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
    files = db.execute(
        "SELECT * FROM task_files WHERE task_id=?", (task_id,)
    ).fetchall()
    task["files"] = [dict(f) for f in files]

    # Slack notification if status changed
    if old_status != new_status:
        notify_slack(task, old_status, new_status)

    return jsonify(task)


@app.delete("/api/tasks/<int:task_id>")
def delete_task(task_id):
    db = get_db()
    db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    db.commit()
    return jsonify({"ok": True})


@app.post("/api/tasks/<int:task_id>/files")
def upload_file(task_id):
    db = get_db()
    if not db.execute("SELECT id FROM tasks WHERE id=?", (task_id,)).fetchone():
        return jsonify({"error": "Task not found"}), 404

    uploaded = request.files.getlist("files")
    if not uploaded:
        return jsonify({"error": "No files provided"}), 400

    results = []
    for f in uploaded:
        file_bytes = f.read()
        mimetype = f.mimetype or "application/octet-stream"
        try:
            drive_id, drive_url = upload_to_drive(file_bytes, f.filename, mimetype)
        except Exception as exc:
            app.logger.warning("Drive upload failed for %s: %s", f.filename, exc)
            drive_id, drive_url = None, None

        cursor = db.execute(
            "INSERT INTO task_files (task_id, filename, drive_file_id, drive_url) VALUES (?,?,?,?)",
            (task_id, f.filename, drive_id, drive_url),
        )
        results.append(
            {
                "id": cursor.lastrowid,
                "task_id": task_id,
                "filename": f.filename,
                "drive_file_id": drive_id,
                "drive_url": drive_url,
            }
        )

    db.commit()
    return jsonify(results), 201


@app.delete("/api/tasks/<int:task_id>/files/<int:file_id>")
def delete_file(task_id, file_id):
    db = get_db()
    db.execute("DELETE FROM task_files WHERE id=? AND task_id=?", (file_id, task_id))
    db.commit()
    return jsonify({"ok": True})


if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5001)
