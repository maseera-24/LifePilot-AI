# LifePilot AI 2.0

A lightweight, agentic AI productivity and personal study-management assistant built with **Python Flask**, **SQLite**, **Vanilla HTML/CSS/JavaScript**, and the official **Google Gen AI SDK (`google-genai`)**.

Designed to run smoothly on an ordinary student laptop with minimal RAM, zero unnecessary frameworks, zero continuous polling, and zero external charting libraries.

---

## Features

- **Agentic AI Assistant (`agent.py`)**
  - Genuine Gemini function calling using `google-genai` (`gemini-3.5-flash-lite` default, configurable via `GEMINI_MODEL`).
  - **11 strictly allowlisted Python tools** with sequential multi-tool execution and `MAX_TOOL_ITERATIONS = 6` loop protection:
    - *Task tools:* `add_task`, `view_tasks`, `edit_task`, `delete_task`, `complete_task`
    - *Study-planning tools:* `create_study_plan`, `view_study_plan`, `reschedule_task`
    - *Analytics tools:* `get_productivity_stats`, `get_streak`, `get_completed_tasks`
  - **Persistent, session-isolated conversation memory** stored in SQLite (bounded recent context window) so follow-ups like *"Make it high priority"* resolve accurately.
  - Preserves Gemini thought signatures and enforces request timeouts (`25s`).

- **Persistent SQLite Database (`database.py`)**
  - Built-in Python `sqlite3` — zero database server to install.
  - Stored in `instance/lifepilot.db` (configurable via `LIFEPILOT_DB_PATH`).
  - 5 normalized tables with indexes and foreign-key cascades: `tasks`, `conversations`, `study_plans`, `study_plan_items`, `daily_activity`.
  - Transactional consistency between `tasks` and `daily_activity` on completion, duplicate completion, reopening, and deletion.

- **Advanced Task Management (`task_manager.py`)**
  - Full CRUD (`title`, `description`, `priority`, `category`, `due_date`, `status`).
  - Strict validation (dates, priorities, lengths, positive integer IDs).
  - Case-insensitive search across title & description, filtering (status, priority, category, overdue), allowlisted sorting, and pagination.

- **Smart Study Planner (`planner.py`)**
  - Priority-weighted, non-overlapping schedule generator with automatic short breaks.
  - Strict Python validator checks `HH:MM` format, zero overlaps, realistic block lengths, and total duration `<= available_hours`.
  - Refuses silent overwrites of an existing plan for the same date (`409 Conflict` until confirmed).
  - Optional Gemini-powered session objectives (off by default to conserve API calls).
  - Session rescheduling (with sibling overlap checks) and completion tracking.

- **Productivity Analytics & Streaks (`analytics.py`)**
  - 100% SQL-aggregated metrics from real SQLite data (total, completed, pending, overdue, completion percentage, category breakdown).
  - Current & longest streak calculation (consecutive calendar days with `>= 1` completed task; future dates excluded).
  - **Zero-dependency inline SVG charts** (7-day bar chart, completed vs. pending donut chart, 30-day trend area/line chart).

- **Modern Responsive Dashboard (`templates/index.html`, `static/style.css`, `static/script.js`)**
  - 6 connected sections: **Overview**, **AI Assistant**, **My Tasks**, **Study Planner**, **Analytics**, **Settings**.
  - **Light & Dark mode** with `localStorage` persistence and zero-flash loading.
  - XSS-safe HTML escaping for all user and AI content.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.11 |
| Backend | Flask 3.1 |
| Database | Built-in `sqlite3` |
| AI SDK | `google-genai` (official Google Gen AI SDK) |
| Config | `python-dotenv` |
| Frontend | HTML5, CSS3 (CSS variables), Vanilla JavaScript, Inline SVG |
| Production Server | Gunicorn (Linux/Render) |

**No React, Node.js, LangChain, Redis, PostgreSQL, Docker, or Chart.js required.**

---

## Project Structure

```text
Chatbot/
├── app.py                  # Flask server & REST/chat endpoints
├── agent.py                # Gemini client, 11 allowlisted tools, memory & loop
├── database.py             # SQLite schema, transactions, activity sync, migration
├── task_manager.py         # Task validation, CRUD, search, filter, sort
├── planner.py              # Priority-weighted study planner & validator
├── analytics.py            # SQL-aggregated stats, streaks, chart series
├── requirements.txt        # flask, google-genai, python-dotenv, gunicorn
├── .env                    # Local secrets (ignored by Git)
├── .gitignore              # Excludes venv/, .env, __pycache__/, instance/, *.db
├── instance/
│   └── lifepilot.db        # Auto-created SQLite database (ignored by Git)
├── templates/
│   └── index.html          # 6-view SPA dashboard
├── static/
│   ├── style.css           # Light/Dark CSS theme & responsive layout
│   └── script.js           # Vanilla JS API client & inline SVG charts
├── tests/
│   ├── test_database.py
│   ├── test_tasks.py
│   ├── test_planner.py
│   ├── test_analytics.py
│   └── test_agent.py
└── README.md
```

---

## Setup & Running Locally (Windows PowerShell)

1. **Activate virtual environment** (already exists as `venv/`):
   ```powershell
   .\venv\Scripts\Activate.ps1
   ```
2. **Install dependencies** (if setting up fresh):
   ```powershell
   pip install -r requirements.txt
   ```
   *(Note: `gunicorn` is for Linux/Render hosting; Windows uses Flask's built-in server locally.)*
3. **Configure `.env`** (never commit this file):
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   # Optional overrides:
   # GEMINI_MODEL=gemini-3.5-flash-lite
   # FLASK_SECRET_KEY=replace-with-a-random-long-string
   # MAX_HISTORY_MESSAGES=12
   # LIFEPILOT_DB_PATH=instance/lifepilot.db
   ```
4. **Run the server**:
   ```powershell
   .\venv\Scripts\python.exe app.py
   ```
5. Open **`http://127.0.0.1:5000`** in your browser.

---

## Running Automated Tests

All tests use Python's built-in `unittest` module and isolated temporary SQLite databases (your real `instance/lifepilot.db` is never modified by tests).

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## API Overview

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Main dashboard web UI |
| `POST` | `/chat` | Multi-tool Gemini assistant with SQLite session memory |
| `GET` | `/api/chat/history` | Recent messages for the current session |
| `POST` | `/api/chat/reset` | Clear current session's chat history |
| `GET` | `/api/tasks` | List tasks (`status`, `priority`, `category`, `search`, `sort`, `order`, `overdue`, `limit`, `offset`) |
| `POST` | `/api/tasks` | Create a validated task |
| `PUT` | `/api/tasks/<id>` | Edit fields or toggle `pending`/`completed` |
| `DELETE` | `/api/tasks/<id>` | Delete task (syncs `daily_activity` atomically) |
| `GET` | `/api/plans` | List saved study plans |
| `POST` | `/api/plans` | Build, validate & save a study plan (`409` if date already exists) |
| `GET` | `/api/plans/<YYYY-MM-DD>` | Get saved study plan for a date |
| `PUT` | `/api/plans/items/<id>` | Reschedule session or toggle completion |
| `DELETE` | `/api/plans/<id>` | Delete a study plan and its sessions |
| `GET` | `/api/stats?period=week` | SQL productivity metrics & SVG chart series |
| `GET` | `/api/streak` | Current & longest streak |
| `GET` | `/api/analytics/completed?period=week` | Completed task history |

---

## Deployment Preparation (GitHub & Render)

### GitHub
1. Verify `.gitignore` excludes `.env`, `venv/`, `__pycache__/`, `*.pyc`, `instance/`, `*.db`, and `*.sqlite3`.
2. Run `git status` before every commit to confirm no secrets or private database files are staged.
3. Commit and push to your repository.

### Render (Web Service)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app`
- **Environment Variables:**
  - `GEMINI_API_KEY` (required)
  - `FLASK_SECRET_KEY` (recommended — keeps session cookies valid across restarts)
  - `GEMINI_MODEL` (optional; defaults to `gemini-3.5-flash-lite`)
  - `LIFEPILOT_DB_PATH` (required if attaching a persistent disk, e.g. `/var/data/lifepilot.db`)

> **Important Render Caveat:** Render's default filesystem is **ephemeral**. Without a configured **Render Persistent Disk** pointed to by `LIFEPILOT_DB_PATH`, your SQLite database will reset on redeploys or container restarts.

---

## Known Limitations

- Single-user local workspace (no login/authentication system; sessions are isolated per signed browser cookie).
- Study plan generator uses deterministic priority-weighted scheduling by default; optional Gemini wording only enriches session objectives and never overrides validated times.
- On Render's free tier without a persistent disk, SQLite storage is temporary.
