"""LifePilot AI - Flask Backend Server.

Routes:
- GET    /                  -> Serves the main web interface.
- POST   /chat              -> Sends user messages to the Gemini AI agent (SQLite session memory).
- GET    /api/chat/history  -> Return bounded conversation history for the current session.
- POST   /api/chat/reset    -> Clear conversation history for the current session (New Chat).
- GET    /api/tasks            -> List tasks with optional search, filters, sorting, and pagination.
- POST   /api/tasks            -> Create a new validated task.
- PUT    /api/tasks/<id>       -> Update task fields or toggle status (pending/completed).
- DELETE /api/tasks/<id>       -> Delete a task by ID.
- GET    /api/plans            -> List saved study plans.
- POST   /api/plans            -> Generate and save a validated study plan.
- GET    /api/plans/<date>     -> Retrieve study plan for YYYY-MM-DD.
- PUT    /api/plans/items/<id> -> Reschedule or toggle completion on a study session.
- DELETE /api/plans/<id>       -> Delete a saved study plan.
- GET    /api/stats            -> SQL-aggregated productivity statistics.
- GET    /api/streak           -> Current and longest streak metrics.
- GET    /api/analytics/completed -> Completed tasks for selected period.
"""

import os
import secrets

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, session
from google.genai import errors as genai_errors

from agent import (
    clear_session_history,
    get_recent_history,
    get_tasks_snapshot,
    initialize_storage,
    run_agent,
)
import analytics
import planner
import task_manager

# Load environment variables from .env for local development.
load_dotenv()

# Ensure the SQLite database exists and safely migrate any legacy tasks on startup.
initialize_storage()

app = Flask(__name__)
# Secret key signs session cookies. Set FLASK_SECRET_KEY in production (e.g. Render).
app.secret_key = os.getenv("FLASK_SECRET_KEY", "").strip() or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# Maximum message length accepted by /chat to keep requests safe and fast.
MAX_MESSAGE_LENGTH = 2000


def _get_session_id() -> str:
    """Return a private random session ID stored in the user's signed cookie."""
    sid = session.get("lifepilot_session_id")
    if not isinstance(sid, str) or not sid:
        sid = secrets.token_urlsafe(24)
        session["lifepilot_session_id"] = sid
    return sid


def _friendly_api_error(error: genai_errors.APIError) -> tuple[str, int]:
    """Translate a Gemini APIError into a beginner-friendly message and HTTP status."""
    status_code = getattr(error, "code", None) or 502
    raw_message = str(error).lower()

    if status_code in (401, 403) or "api key" in raw_message or "permission" in raw_message:
        return (
            "Gemini rejected the API key. Please check that GEMINI_API_KEY in your .env file "
            "is valid and has access to the Gemini API.",
            401,
        )
    if status_code == 404 or "not found" in raw_message:
        return (
            "The configured Gemini model was not found. Please check GEMINI_MODEL in your .env "
            "file (or remove it to use the default Flash model).",
            502,
        )
    if status_code == 429 or "quota" in raw_message or "rate limit" in raw_message:
        return (
            "Gemini rate limit or quota reached. Please wait a moment and try again.",
            429,
        )
    if status_code == 503 or "unavailable" in raw_message or "high demand" in raw_message:
        return (
            "Gemini is temporarily busy due to high demand. Please try again in a few seconds.",
            503,
        )
    if status_code == 400:
        return (
            "The request to Gemini could not be processed. Please try rephrasing your message.",
            400,
        )

    return (
        "Could not reach Gemini right now. Please check your internet connection and try again.",
        502,
    )


@app.route("/", methods=["GET"])
def index():
    """Render the main LifePilot AI chat page."""
    return render_template("index.html")


@app.route("/chat", methods=["POST"])
def chat():
    """Accept a JSON message from the frontend and return the AI agent's response."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request. Please send a JSON body with a 'message'."}), 400

    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Please enter a message before sending."}), 400

    clean_message = message.strip()
    if len(clean_message) > MAX_MESSAGE_LENGTH:
        return (
            jsonify({"error": f"Message is too long. Please keep it under {MAX_MESSAGE_LENGTH} characters."}),
            400,
        )

    session_id = _get_session_id()

    try:
        result = run_agent(clean_message, session_id=session_id)
        return jsonify(result), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        # e.g., GEMINI_API_KEY missing from .env
        return jsonify({"error": str(exc), "tasks": get_tasks_snapshot()}), 500
    except genai_errors.APIError as exc:
        friendly_message, http_status = _friendly_api_error(exc)
        return jsonify({"error": friendly_message, "tasks": get_tasks_snapshot()}), http_status
    except Exception:
        return (
            jsonify({
                "error": "Something unexpected went wrong while talking to LifePilot AI. Please try again.",
                "tasks": get_tasks_snapshot(),
            }),
            500,
        )


@app.route("/api/chat/history", methods=["GET"])
def api_chat_history():
    """Return bounded conversation history for the current browser session."""
    session_id = _get_session_id()
    try:
        return jsonify({"history": get_recent_history(session_id)}), 200
    except Exception:
        return jsonify({"error": "Could not load conversation history."}), 500


@app.route("/api/chat/reset", methods=["POST"])
def api_chat_reset():
    """Clear conversation history for the current session only (New Chat)."""
    session_id = _get_session_id()
    try:
        cleared = clear_session_history(session_id)
        return jsonify({"cleared": cleared, "status": "ok"}), 200
    except Exception:
        return jsonify({"error": "Could not reset conversation history."}), 500


@app.route("/api/tasks", methods=["GET"])
def api_list_tasks():
    """Return filtered, searched, and sorted tasks from SQLite."""
    status = request.args.get("status")
    priority = request.args.get("priority")
    category = request.args.get("category")
    search = request.args.get("search") or request.args.get("q")
    sort_by = request.args.get("sort", "id")
    sort_order = request.args.get("order", "asc")
    overdue_only = request.args.get("overdue", "").strip().lower() in ("1", "true", "yes")

    raw_limit = request.args.get("limit")
    raw_offset = request.args.get("offset", "0")
    try:
        limit = int(raw_limit) if raw_limit is not None else task_manager.DEFAULT_LIST_LIMIT
        offset = int(raw_offset)
    except ValueError:
        return jsonify({"error": "Query parameters 'limit' and 'offset' must be whole numbers."}), 400

    try:
        tasks = task_manager.list_tasks(
            status=status,
            priority=priority,
            category=category,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            overdue_only=overdue_only,
            limit=limit,
            offset=offset,
        )
        return jsonify({
            "tasks": tasks,
            "count": len(tasks),
            "categories": task_manager.get_categories(),
        }), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not load tasks from the database."}), 500


@app.route("/api/tasks", methods=["POST"])
def api_create_task():
    """Validate and create a new task."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request. Please send a JSON body."}), 400

    try:
        created = task_manager.create_task(
            title=data.get("title"),
            description=data.get("description", ""),
            priority=data.get("priority", "medium"),
            category=data.get("category", "general"),
            due_date=data.get("due_date"),
        )
        return jsonify({"task": created}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not save the task to the database."}), 500


@app.route("/api/tasks/<task_id>", methods=["PUT"])
def api_update_task(task_id):
    """Update one or more fields of an existing task."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request. Please send a JSON body."}), 400

    kwargs = {}
    for field in ("title", "description", "priority", "category", "due_date", "status"):
        if field in data:
            kwargs[field] = data[field]

    try:
        updated = task_manager.update_task(task_id, **kwargs)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not update the task in the database."}), 500

    if updated is None:
        return jsonify({"error": f"Task #{task_id} was not found."}), 404
    return jsonify({"task": updated}), 200


@app.route("/api/tasks/<task_id>", methods=["DELETE"])
def api_delete_task(task_id):
    """Delete a task by ID."""
    try:
        deleted = task_manager.delete_task(task_id)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not delete the task from the database."}), 500

    if deleted is None:
        return jsonify({"error": f"Task #{task_id} was not found."}), 404
    return jsonify({"deleted": deleted}), 200


# ---------------------------------------------------------------------------
# Study Planner APIs
# ---------------------------------------------------------------------------

@app.route("/api/plans", methods=["GET"])
def api_list_plans():
    """Return saved study plans (most recent date first)."""
    raw_limit = request.args.get("limit", "30")
    try:
        limit = int(raw_limit)
    except ValueError:
        return jsonify({"error": "Query parameter 'limit' must be a whole number."}), 400

    try:
        plans = planner.list_plans(limit=limit)
        return jsonify({"plans": plans, "count": len(plans)}), 200
    except Exception:
        return jsonify({"error": "Could not load study plans."}), 500


@app.route("/api/plans", methods=["POST"])
def api_create_plan():
    """Validate, build, and save a daily study plan."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request. Please send a JSON body."}), 400

    try:
        plan = planner.create_plan(
            plan_date=data.get("date") or data.get("plan_date"),
            available_hours=data.get("available_hours"),
            subjects=data.get("subjects"),
            priorities=data.get("priorities") if isinstance(data.get("priorities"), dict) else None,
            preferences=str(data.get("preferences") or ""),
            start_time=data.get("start_time"),
            title=data.get("title"),
            replace_existing=bool(data.get("replace_existing", False)),
            use_ai=bool(data.get("use_ai", False)),
        )
        return jsonify({"plan": plan}), 201
    except FileExistsError as exc:
        return jsonify({"error": str(exc), "code": "PLAN_EXISTS"}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not save the study plan."}), 500


@app.route("/api/plans/<plan_date>", methods=["GET"])
def api_get_plan_by_date(plan_date):
    """Retrieve the saved study plan for YYYY-MM-DD."""
    try:
        plan = planner.get_plan_by_date(plan_date)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not retrieve the study plan."}), 500

    if plan is None:
        return jsonify({"plan": None, "message": f"No study plan saved for {plan_date}."}), 404
    return jsonify({"plan": plan}), 200


@app.route("/api/plans/items/<item_id>", methods=["PUT"])
def api_update_plan_item(item_id):
    """Reschedule or toggle completion status of a study session item."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request. Please send a JSON body."}), 400

    try:
        updated = planner.update_plan_item(
            item_id=item_id,
            start_time=data.get("start_time"),
            end_time=data.get("end_time"),
            description=data.get("description"),
            status=data.get("status"),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not update the study session."}), 500

    if updated is None:
        return jsonify({"error": f"Study session #{item_id} was not found."}), 404
    return jsonify({"item": updated}), 200


@app.route("/api/plans/<plan_id>", methods=["DELETE"])
def api_delete_plan(plan_id):
    """Delete a saved study plan and its items."""
    try:
        deleted = planner.delete_plan(plan_id)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not delete the study plan."}), 500

    if not deleted:
        return jsonify({"error": f"Study plan #{plan_id} was not found."}), 404
    return jsonify({"status": "deleted", "id": int(plan_id)}), 200


# ---------------------------------------------------------------------------
# Analytics & Streak APIs
# ---------------------------------------------------------------------------

@app.route("/api/stats", methods=["GET"])
def api_stats():
    """Return real SQL-aggregated productivity statistics."""
    period = request.args.get("period", "week")
    try:
        return jsonify(analytics.get_stats(period=period)), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not compute productivity statistics."}), 500


@app.route("/api/streak", methods=["GET"])
def api_streak():
    """Return current and longest streak metrics."""
    try:
        return jsonify(analytics.get_streaks()), 200
    except Exception:
        return jsonify({"error": "Could not calculate streak metrics."}), 500


@app.route("/api/analytics/completed", methods=["GET"])
def api_completed_history():
    """Return tasks completed within the requested period."""
    period = request.args.get("period", "week")
    try:
        items = analytics.get_completed_tasks(period=period)
        return jsonify({"period": period, "count": len(items), "tasks": items}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        return jsonify({"error": "Could not load completed task history."}), 500


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug_mode = os.getenv("FLASK_DEBUG", "0") == "1"
    app.run(host="127.0.0.1", port=port, debug=debug_mode)
