"""
Smart Queue - Flask application.

Serves the existing static pages plus a small JSON API backed by SQLite locally
or Supabase PostgreSQL when DATABASE_URL is configured.

Run locally:
    python app.py

Production:
    See VERCEL.md (Vercel + Supabase) or DEPLOYMENT.md (PythonAnywhere + WSGI).
"""

from __future__ import annotations

import io
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import qrcode
import qrcode.image.svg
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    jsonify,
    request,
    send_from_directory,
    session,
)

import queue_logic as ql

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def env_text(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip()
    return value or default


def load_secret_key() -> str:
    """Use SECRET_KEY from the environment, or a persisted local key."""
    configured = os.environ.get("SECRET_KEY", "").strip()
    if configured and configured != "replace-me-with-a-long-random-string":
        return configured

    key_file = PROJECT_DIR / "instance" / "secret_key"
    try:
        if key_file.exists():
            existing = key_file.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        key_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        key_file.write_text(generated, encoding="utf-8")
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
        return generated
    except OSError:
        # Last resort: works, but sessions reset when the process restarts.
        return secrets.token_hex(32)


APP_BASE_URL = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
ADMIN_PIN = env_text("ADMIN_PIN", "1234")
SERVICE_NAME = env_text("SERVICE_NAME", "General Service")
QUEUE_SLUG = env_text("QUEUE_SLUG", "main")
MAX_QUEUE_SIZE = max(1, env_int("MAX_QUEUE_SIZE", 200))
COOKIE_SECURE = env_bool("COOKIE_SECURE", False)

app = Flask(__name__, static_folder=None)
app.config.update(
    SECRET_KEY=load_secret_key(),
    SESSION_COOKIE_NAME="sq_admin",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=COOKIE_SECURE,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=64 * 1024,
)

# Create the database/tables on startup. Safe to run on every request/import.
ql.init_db()

if ADMIN_PIN == "1234":
    print(
        "WARNING: ADMIN_PIN is still the default '1234'. "
        "Change it before showing this app to real customers. "
        "Admin login is automatically disabled on public (non-local) URLs "
        "until you do."
    )


# ---------------------------------------------------------------------------
# Small in-memory rate limiter
# ---------------------------------------------------------------------------
# NOTE: this is per-process. The free PythonAnywhere plan uses a single web
# worker, so it is effective there. If you scale to multiple workers, move
# this to the database or a shared cache.

_RATE_LIMITS: dict[str, tuple[int, int]] = {
    "public_read": (1200, 60),
    "join": (60, 60),
    "ticket": (600, 60),
    "feedback": (30, 60),
    "login": (6, 300),
    "admin": (600, 60),
    "qr": (120, 60),
}

_rate_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_rate_lock = threading.Lock()


def client_ip() -> str:
    return request.remote_addr or "unknown"


def rate_limit_exceeded(bucket: str, key: str | None = None) -> int:
    """Return 0 if allowed, otherwise the number of seconds to wait."""
    limit, window = _RATE_LIMITS.get(bucket, (120, 60))
    identity = key or client_ip()
    now = time.monotonic()
    with _rate_lock:
        hits = _rate_hits[(bucket, identity)]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            retry = int(window - (now - hits[0])) + 1
            return max(1, retry)
        hits.append(now)
        # Opportunistic cleanup so the dict cannot grow forever.
        if len(_rate_hits) > 5000:
            for store_key in list(_rate_hits.keys()):
                if not _rate_hits[store_key]:
                    del _rate_hits[store_key]
    return 0


def enforce_rate_limit(bucket: str, key: str | None = None) -> None:
    retry = rate_limit_exceeded(bucket, key)
    if retry:
        raise ql.QueueError(
            "Too many requests. Please wait a moment and try again.",
            code="rate_limited",
            status=429,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def public_base_url() -> str:
    """The address the QR code should point at.

    APP_BASE_URL wins. If it is still a localhost value but the request
    arrived on a public hostname, use the real hostname instead so a deployed
    QR code can never silently point at localhost.
    """
    detected = request.url_root.rstrip("/")
    if not APP_BASE_URL:
        return detected
    if ql.is_local_url(APP_BASE_URL) and not ql.is_local_url(detected):
        return detected
    return APP_BASE_URL


def join_url() -> str:
    return ql.join_url(public_base_url(), QUEUE_SLUG)


def json_body() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ql.QueueError(
            "Invalid request. Please send JSON.",
            code="invalid_request",
            status=400,
        )
    return data


def ticket_token_from_request() -> str:
    """Ticket secrets travel in a header, never in a URL query string.

    Keeping them out of the URL avoids leaking them into server access logs,
    browser history syncing and Referer headers.
    """
    token = request.headers.get("X-Ticket-Token", "").strip()
    if token:
        return token
    # Fallback for manual testing / API clients only.
    return request.args.get("token", "").strip()


def admin_required(view: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if not session.get("admin"):
            return (
                jsonify(
                    ok=False,
                    error="Staff login required.",
                    code="not_authenticated",
                ),
                401,
            )
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            supplied = request.headers.get("X-CSRF-Token", "")
            expected = session.get("csrf", "")
            if (
                not supplied
                or not expected
                or not secrets.compare_digest(str(supplied), str(expected))
            ):
                return (
                    jsonify(
                        ok=False,
                        error="Your session expired. Please reload and sign in again.",
                        code="invalid_csrf",
                    ),
                    403,
                )
        return view(*args, **kwargs)

    return wrapped


def admin_payload(state: dict[str, Any] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "ok": True,
        "authenticated": True,
        "csrf": session.get("csrf", ""),
        "serviceName": SERVICE_NAME,
        "queueSlug": QUEUE_SLUG,
        "joinUrl": join_url(),
        "isLocal": ql.is_local_url(join_url()),
    }
    if state is not None:
        data["state"] = state
    return data


# ---------------------------------------------------------------------------
# Error handling / security headers
# ---------------------------------------------------------------------------


@app.errorhandler(ql.QueueError)
def handle_queue_error(error: ql.QueueError) -> tuple[Response, int]:
    response = jsonify(
        ok=False,
        error=error.message,
        code=error.code,
        field=error.field,
    )
    if error.status == 429:
        response.headers["Retry-After"] = "60"
    return response, error.status


@app.errorhandler(404)
def handle_404(_error: Any) -> tuple[Response, int] | tuple[str, int]:
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error="Not found.", code="not_found"), 404
    return "Page not found.", 404


@app.errorhandler(413)
def handle_413(_error: Any) -> tuple[Response, int]:
    return (
        jsonify(
            ok=False,
            error="Request is too large.",
            code="payload_too_large",
        ),
        413,
    )


@app.after_request
def security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )
    response.headers.setdefault(
        "Permissions-Policy", "camera=(self), microphone=(), geolocation=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'",
    )
    if request.is_secure:
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# Static pages (whitelisted only)
# ---------------------------------------------------------------------------


def send_page(filename: str) -> Response:
    response = send_from_directory(PROJECT_DIR, filename, max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


for _name in ("index", "join", "ticket", "staff", "display"):
    app.add_url_rule(
        f"/{_name}.html",
        endpoint=f"page_{_name}_html",
        view_func=lambda n=_name: send_page(f"{n}.html"),
    )
    if _name != "index":
        app.add_url_rule(
            f"/{_name}",
            endpoint=f"page_{_name}",
            view_func=lambda n=_name: send_page(f"{n}.html"),
        )


@app.get("/")
def page_home() -> Response:
    return send_page("index.html")


@app.get("/css/<path:filename>")
def css_asset(filename: str) -> Response:
    return send_from_directory(PROJECT_DIR / "css", filename, max_age=0)


@app.get("/js/<path:filename>")
def js_asset(filename: str) -> Response:
    return send_from_directory(PROJECT_DIR / "js", filename, max_age=0)


@app.get("/robots.txt")
def robots() -> Response:
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status=204)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@app.get("/api/health")
def api_health() -> Response:
    return jsonify(ok=True, service="smart-queue")


@app.get("/api/public/status")
def api_public_status() -> Response:
    enforce_rate_limit("public_read")
    status = ql.get_public_status(
        service_name=SERVICE_NAME,
        queue_slug=QUEUE_SLUG,
        base_url=public_base_url(),
        max_queue_size=MAX_QUEUE_SIZE,
    )
    return jsonify(ok=True, **status)


@app.post("/api/public/join")
def api_public_join() -> tuple[Response, int]:
    enforce_rate_limit("join")
    body = json_body()
    idempotency_key = request.headers.get("Idempotency-Key", "")

    result = ql.join_customer(
        name=body.get("name"),
        party_size=body.get("partySize", 1),
        phone=body.get("phone", ""),
        notes=body.get("notes", ""),
        idempotency_key=idempotency_key,
        max_queue_size=MAX_QUEUE_SIZE,
        service_name=SERVICE_NAME,
        queue_slug=QUEUE_SLUG,
        base_url=public_base_url(),
    )
    replayed = bool(result.pop("replayed", False))
    return jsonify(result), (200 if replayed else 201)


@app.get("/api/public/ticket/<ticket_id>")
def api_public_ticket(ticket_id: str) -> Response:
    enforce_rate_limit("ticket")
    if len(ticket_id) > 64:
        raise ql.NotFound()
    data = ql.get_ticket_public(
        ticket_id=ticket_id,
        token=ticket_token_from_request(),
        service_name=SERVICE_NAME,
    )
    return jsonify(ok=True, **data)


@app.post("/api/public/ticket/<ticket_id>/leave")
def api_public_leave(ticket_id: str) -> Response:
    enforce_rate_limit("ticket")
    if len(ticket_id) > 64:
        raise ql.NotFound()
    ql.leave_queue(ticket_id, ticket_token_from_request())
    return jsonify(ok=True)


@app.post("/api/public/ticket/<ticket_id>/feedback")
def api_public_feedback(ticket_id: str) -> Response:
    enforce_rate_limit("feedback")
    if len(ticket_id) > 64:
        raise ql.NotFound()
    body = json_body()
    ql.add_feedback(
        ticket_id=ticket_id,
        token=ticket_token_from_request(),
        rating=body.get("rating"),
        comment=body.get("comment", ""),
    )
    return jsonify(ok=True)


@app.get("/api/public/qr.<kind>")
def api_public_qr(kind: str) -> Response:
    enforce_rate_limit("qr")
    if kind not in {"svg", "png"}:
        raise ql.NotFound()

    target = join_url()
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target)
    qr.make(fit=True)

    buffer = io.BytesIO()
    if kind == "svg":
        image = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        image.save(buffer)
        mimetype = "image/svg+xml"
    else:
        from qrcode.image.pure import PyPNGImage

        image = qr.make_image(image_factory=PyPNGImage)
        image.save(buffer)
        mimetype = "image/png"

    response = Response(buffer.getvalue(), mimetype=mimetype)
    response.headers["Cache-Control"] = "no-store"
    filename = f"smart-queue-qr.{kind}"
    if request.args.get("download") == "1":
        response.headers["Content-Disposition"] = (
            f'attachment; filename="{filename}"'
        )
    return response


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


@app.get("/api/admin/session")
def api_admin_session() -> Response:
    if not session.get("admin"):
        return jsonify(
            ok=True,
            authenticated=False,
            serviceName=SERVICE_NAME,
        )
    return jsonify(admin_payload())


@app.post("/api/admin/login")
def api_admin_login() -> Response:
    enforce_rate_limit("login")
    if ADMIN_PIN == "1234" and not ql.is_local_url(public_base_url()):
        raise ql.QueueError(
            "Admin login is disabled because the default PIN is still in use. "
            "Set a private ADMIN_PIN in the server configuration and reload the app.",
            code="default_pin",
            status=503,
        )
    body = json_body()
    supplied = str(body.get("pin", "")).strip()

    if not supplied or not secrets.compare_digest(supplied, ADMIN_PIN):
        return (
            jsonify(
                ok=False,
                error="Incorrect PIN.",
                code="invalid_pin",
            ),
            401,
        )

    session.clear()
    session.permanent = True
    session["admin"] = True
    session["csrf"] = secrets.token_urlsafe(32)
    return jsonify(admin_payload())


@app.post("/api/admin/logout")
@admin_required
def api_admin_logout() -> Response:
    session.clear()
    return jsonify(ok=True)


@app.get("/api/admin/state")
@admin_required
def api_admin_state() -> Response:
    return jsonify(admin_payload(ql.get_full_state(SERVICE_NAME)))


@app.post("/api/admin/action/<action>")
@admin_required
def api_admin_action(action: str) -> Response:
    enforce_rate_limit("admin")
    body = json_body()
    ticket_id = str(body.get("id", "")).strip()
    if len(ticket_id) > 64:
        raise ql.NotFound()

    if action == "next":
        state = ql.admin_call_next(SERVICE_NAME)
    elif action == "serve":
        state = ql.admin_serve(ticket_id, SERVICE_NAME)
    elif action == "skip":
        state = ql.admin_skip(ticket_id, SERVICE_NAME)
    elif action == "recall":
        state = ql.admin_recall(ticket_id, SERVICE_NAME)
    elif action == "remove":
        state = ql.admin_remove(ticket_id, SERVICE_NAME)
    else:
        raise ql.QueueError(
            "Unknown action.",
            code="unknown_action",
            status=404,
        )
    return jsonify(admin_payload(state))


@app.post("/api/admin/reset")
@admin_required
def api_admin_reset() -> Response:
    enforce_rate_limit("admin")
    body = json_body()
    state = ql.admin_reset(bool(body.get("demo")), SERVICE_NAME)
    return jsonify(admin_payload(state))


@app.post("/api/admin/occupancy")
@admin_required
def api_admin_occupancy() -> Response:
    enforce_rate_limit("admin")
    body = json_body()
    state = ql.admin_set_occupancy(
        body.get("count"), body.get("source", "manual"), SERVICE_NAME
    )
    return jsonify(admin_payload(state))


# ---------------------------------------------------------------------------
# Local development entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = env_int("PORT", 5000)
    print(f"Smart Queue running at http://localhost:{port}")
    print(f"Service: {SERVICE_NAME} · queue: {QUEUE_SLUG}")
    database_label = (
        "Supabase PostgreSQL (DATABASE_URL)"
        if ql.uses_postgres()
        else ql.get_db_path()
    )
    print(f"Database: {database_label}")
    app.run(host="127.0.0.1", port=port, debug=env_bool("FLASK_DEBUG", False))
