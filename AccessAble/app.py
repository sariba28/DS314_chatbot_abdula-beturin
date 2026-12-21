"""AccessAble - accessibility information chatbot for SDG 11 (Flask + SQLite).

Run:  python app.py
Environment variables (all optional except ADMIN_PASSWORD for the /admin page):
  ADMIN_PASSWORD   password for the administrator page (no default; /admin is disabled without it)
  SECRET_KEY       session signing key (a random one is generated on each start if unset)
  ACCESSABLE_DB    path of the SQLite file (default: accessable.db next to app.py)
  PORT             port number (default 5000)
  FLASK_DEBUG      set to 1 to enable Flask debug mode (never on a shared/public machine)
  COOKIE_SECURE    set to 1 when the site is served over HTTPS
  TRUST_PROXY      set to 1 behind a reverse proxy so visitors' real IPs are used for rate limits
  LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
                   optional: any OpenAI-compatible LLM. Without all three the chatbot runs in offline mode.
"""
import hmac
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from flask import (Flask, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from chatbot import agent
from chatbot.directory import PLACES, search_places
from chatbot.memory import MEMORY

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ACCESSABLE_DB", os.path.join(BASE_DIR, "accessable.db"))
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

app = Flask(__name__)
if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
    MAX_CONTENT_LENGTH=32 * 1024,  # reject oversized request bodies
)
if not os.environ.get("SECRET_KEY"):
    app.logger.warning("SECRET_KEY is not set; a random key is used and admin sessions reset on restart.")
if not ADMIN_PASSWORD:
    app.logger.warning("ADMIN_PASSWORD is not set; the /admin page is disabled until it is set.")

# --- Limits -----------------------------------------------------------------
LOGIN_MAX_FAILURES, LOGIN_WINDOW = 5, 300      # 5 wrong passwords per 5 minutes per IP
REPORT_MAX, REPORT_WINDOW = 10, 600            # 10 reports per 10 minutes per IP
CHAT_MAX, CHAT_WINDOW = 40, 600                # 40 chat messages per 10 minutes per IP (protects free LLM quotas)
FIELD_LIMITS = {"place_name": 120, "category": 60, "report_type": 60,
                "description": 1500, "contact": 120}
FIELD_LABELS = {"place_name": "Place name", "category": "Category", "report_type": "Report type",
                "description": "Description", "contact": "Contact"}
REQUIRED_FIELDS = ("place_name", "category", "report_type", "description")
CATEGORIES = ("Healthcare", "Education", "Government", "Shopping", "Transport", "Other")
REPORT_TYPES = ("Accessible feature available", "Accessibility barrier",
                "Facility needs repair", "Information update")
REPORT_STATUSES = ("Reviewed", "Rejected")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# --- Database ---------------------------------------------------------------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS reports (
      id INTEGER PRIMARY KEY AUTOINCREMENT, place_name TEXT NOT NULL,
      category TEXT NOT NULL, report_type TEXT NOT NULL, description TEXT NOT NULL,
      contact TEXT, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending'
    )""")
    conn.commit()
    conn.close()

# --- Small in-memory rate limiter (per process; enough for a classroom app) --
_events = {}

def _recent(key, window):
    now = time.monotonic()
    recent = [t for t in _events.get(key, []) if now - t < window]
    if recent:
        _events[key] = recent
    else:
        _events.pop(key, None)
    return recent

def is_limited(key, limit, window):
    return len(_recent(key, window)) >= limit

def record_event(key, window):
    recent = _recent(key, window)
    recent.append(time.monotonic())
    _events[key] = recent

def client_id():
    return request.remote_addr or "unknown"

# --- CSRF protection for the administrator forms ----------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]

app.jinja_env.globals["csrf_token"] = csrf_token

def check_csrf():
    expected = session.get("csrf", "")
    sent = request.form.get("csrf_token", "")
    if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        abort(400, description="Invalid or missing security token. Reload the page and try again.")

# --- Response headers and error handling ------------------------------------
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data:; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")

@app.after_request
def set_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if not app.debug:
        resp.headers.setdefault("Content-Security-Policy", CSP)
    if request.path.startswith("/admin"):
        resp.headers["Cache-Control"] = "no-store"
    return resp

@app.errorhandler(HTTPException)
def http_error(e):
    """Return JSON (not an HTML page) for errors on /api/ routes so main.js can read them."""
    if request.path.startswith("/api/"):
        return jsonify(ok=False, message=e.description), e.code
    return e

# --- Public pages and API ---------------------------------------------------
@app.route("/")
def home():
    return render_template("index.html", places=PLACES)

@app.route("/health")
def health():
    return jsonify(status="ok")

@app.route("/api/places")
def places_api():
    return jsonify(search_places(q=request.args.get("q", "")[:100],
                                 category=request.args.get("category", ""),
                                 feature=request.args.get("feature", "")))

def chat_session_id():
    """Anonymous id kept in the signed session cookie; conversation memory is keyed by it."""
    if "sid" not in session:
        session["sid"] = secrets.token_urlsafe(16)
    return session["sid"]

@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    message = data.get("message", "") if isinstance(data, dict) else ""
    if not isinstance(message, str) or not message.strip():
        return jsonify(reply="Please type a question.", action="empty", tools_used=[], sources=[], trace=[])
    key = ("chat", client_id())
    if is_limited(key, CHAT_MAX, CHAT_WINDOW):
        return jsonify(ok=False, message="You are sending messages very quickly. Please wait a few minutes and try again."), 429
    record_event(key, CHAT_WINDOW)
    try:
        result = agent.respond(chat_session_id(), message)
    except Exception:
        app.logger.exception("Chat failed")
        return jsonify(reply="Sorry, something went wrong on my side. Please try again.", action="error",
                       tools_used=[], sources=[], trace=[]), 500
    return jsonify(result)

@app.post("/api/chat/reset")
def chat_reset():
    MEMORY.clear(chat_session_id())
    return jsonify(ok=True, message="Conversation memory cleared.")

def validate_report(data):
    """Return (values, error_message). Exactly one of them is None."""
    values = {}
    for key in FIELD_LIMITS:
        raw = data.get(key, "")
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            return None, "Please complete all required fields."
        values[key] = raw.strip()
    if any(not values[k] for k in REQUIRED_FIELDS):
        return None, "Please complete all required fields."
    for key, limit in FIELD_LIMITS.items():
        if len(values[key]) > limit:
            return None, f"{FIELD_LABELS[key]} is too long (maximum {limit} characters)."
    if values["category"] not in CATEGORIES:
        return None, "Please choose a valid category."
    if values["report_type"] not in REPORT_TYPES:
        return None, "Please choose a valid report type."
    if values["contact"] and not EMAIL_RE.match(values["contact"]):
        return None, "Please enter a valid email address or leave the contact field blank."
    return values, None

@app.route("/api/report", methods=["POST"])
def report():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Invalid request."), 400
    values, error = validate_report(data)
    if error:
        return jsonify(ok=False, message=error), 400
    key = ("report", client_id())
    if is_limited(key, REPORT_MAX, REPORT_WINDOW):
        return jsonify(ok=False, message="Too many reports submitted. Please try again later."), 429
    created = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    try:
        conn = db()
        conn.execute(
            "INSERT INTO reports(place_name,category,report_type,description,contact,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (values["place_name"], values["category"], values["report_type"],
             values["description"], values["contact"], created))
        conn.commit()
    except sqlite3.Error:
        app.logger.exception("Could not save report")
        return jsonify(ok=False, message="Could not save your report. Please try again later."), 500
    record_event(key, REPORT_WINDOW)
    return jsonify(ok=True, message="Thank you. Your report was received and marked pending review.")

# --- Administrator area -----------------------------------------------------
@app.route("/admin", methods=["GET", "POST"])
def admin():
    disabled = not ADMIN_PASSWORD
    if request.method == "POST":
        check_csrf()
        if disabled:
            flash("Administrator login is disabled. Set the ADMIN_PASSWORD environment variable and restart the server.")
            return render_template("admin_login.html", disabled=True), 503
        key = ("login", client_id())
        if is_limited(key, LOGIN_MAX_FAILURES, LOGIN_WINDOW):
            flash("Too many failed attempts. Please wait a few minutes and try again.")
            return render_template("admin_login.html", disabled=False), 429
        sent = request.form.get("password", "")
        if hmac.compare_digest(sent.encode(), ADMIN_PASSWORD.encode()):
            session.clear()              # new session on login (prevents session fixation)
            session.permanent = True
            session["admin"] = True
            return redirect(url_for("admin"))
        record_event(key, LOGIN_WINDOW)
        flash("Incorrect password.")
        return render_template("admin_login.html", disabled=False), 401
    if not session.get("admin"):
        return render_template("admin_login.html", disabled=disabled)
    reports = db().execute("SELECT * FROM reports ORDER BY id DESC").fetchall()
    return render_template("admin.html", reports=reports)

@app.post("/admin/report/<int:rid>/<status>")
def update_report(rid, status):
    if not session.get("admin"):
        return redirect(url_for("admin"))
    check_csrf()
    if status not in REPORT_STATUSES:
        flash("Invalid status.")
        return redirect(url_for("admin"))
    conn = db()
    cur = conn.execute("UPDATE reports SET status=? WHERE id=?", (status, rid))
    conn.commit()
    if cur.rowcount == 0:
        flash("Report not found.")
    return redirect(url_for("admin"))

@app.post("/admin/logout")
def logout():
    if session.get("admin"):
        check_csrf()
    session.clear()
    return redirect(url_for("admin"))

init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)),
            debug=os.environ.get("FLASK_DEBUG") == "1")
