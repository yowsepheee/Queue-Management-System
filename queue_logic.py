"""
Smart Queue - queue domain logic and SQLite persistence.

This module is a direct server-side port of the original js/store.js queue
rules so that the existing UI behaviour is preserved:

  * tickets start at Q-101 and increase
  * statuses are waiting / serving / served / skipped
  * only one ticket is "serving" at a time
  * if nobody is serving, the first waiting ticket is called automatically
  * wait estimates use a rolling average of real service durations
  * "call next" marks the current ticket served before calling the next one

Everything here runs on the server. Queue numbers are assigned inside a
BEGIN IMMEDIATE transaction, so two simultaneous customers can never receive
the same number.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterator

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

DEFAULT_AVG_SERVICE_MIN = 4.0
TICKET_START = 101
MAX_SAMPLES = 30
AVG_WINDOW = 20

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_DIR / "instance" / "queue.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queue (
    id         TEXT PRIMARY KEY,
    ticket_num INTEGER NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    party_size INTEGER NOT NULL DEFAULT 1,
    phone      TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'waiting'
               CHECK (status IN ('waiting','serving','served','skipped')),
    joined_at  INTEGER NOT NULL,
    called_at  INTEGER,
    served_at  INTEGER,
    skipped_at INTEGER,
    token_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_queue_status_joined
    ON queue(status, joined_at);

CREATE TABLE IF NOT EXISTS occupancy (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    physical_count INTEGER NOT NULL DEFAULT 0,
    last_updated   INTEGER,
    source         TEXT NOT NULL DEFAULT 'manual'
);

CREATE TABLE IF NOT EXISTS idempotency (
    key        TEXT PRIMARY KEY,
    ticket_id  TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_idempotency_created
    ON idempotency(created_at);

CREATE TABLE IF NOT EXISTS feedback (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id  TEXT NOT NULL,
    ticket     TEXT NOT NULL,
    rating     TEXT NOT NULL,
    comment    TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
"""


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class QueueError(Exception):
    """A friendly, safe-to-show error."""

    def __init__(
        self,
        message: str,
        code: str = "error",
        status: int = 400,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.field = field


class NotFound(QueueError):
    def __init__(self, message: str = "Ticket not found.") -> None:
        super().__init__(message, code="not_found", status=404)


# --------------------------------------------------------------------------
# Database helpers
# --------------------------------------------------------------------------


def now_ms() -> int:
    return int(time.time() * 1000)


def get_db_path() -> str:
    raw = os.environ.get("DATABASE_PATH", "").strip()
    if not raw:
        return str(DEFAULT_DB_PATH)
    p = Path(raw)
    if not p.is_absolute():
        p = PROJECT_DIR / p
    return str(p)


def connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None -> autocommit mode. We control transactions
    # explicitly with BEGIN IMMEDIATE so concurrent writers are serialized.
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Serialize writes with an immediate write lock."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def init_db(db_path: str | None = None) -> None:
    """Create tables and defaults if they do not exist. Safe to call often."""
    conn = connect(db_path)
    try:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            # Some network filesystems do not support WAL. Rollback journal
            # mode still works correctly.
            pass

        conn.executescript(SCHEMA)

        with transaction(conn):
            defaults = {
                "schema_version": "1",
                "next_ticket": str(TICKET_START),
                "avg_service_min": str(DEFAULT_AVG_SERVICE_MIN),
                "service_samples": "[]",
            }
            for key, value in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)",
                    (key, value),
                )

            conn.execute(
                "INSERT OR IGNORE INTO occupancy"
                "(id, physical_count, last_updated, source) "
                "VALUES (1, 0, NULL, 'manual')"
            )

            # Repair a restored/edited database whose meta is behind the
            # highest ticket already issued.
            row = conn.execute(
                "SELECT COALESCE(MAX(ticket_num), ?) AS m FROM queue",
                (TICKET_START - 1,),
            ).fetchone()
            highest = int(row["m"] or (TICKET_START - 1))
            current = int(get_meta(conn, "next_ticket", TICKET_START))
            if current <= highest:
                set_meta(conn, "next_ticket", highest + 1)

            # Guarantee the "one serving ticket" invariant.
            serving = conn.execute(
                "SELECT id FROM queue WHERE status = 'serving' "
                "ORDER BY COALESCE(called_at, 0) ASC, joined_at ASC"
            ).fetchall()
            for extra in serving[1:]:
                conn.execute(
                    "UPDATE queue SET status = 'waiting', called_at = NULL "
                    "WHERE id = ?",
                    (extra["id"],),
                )

            # Keep the idempotency table small.
            cutoff = now_ms() - 7 * 24 * 60 * 60 * 1000
            conn.execute(
                "DELETE FROM idempotency WHERE created_at < ?", (cutoff,)
            )
    finally:
        conn.close()


def get_meta(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return default if row is None else row["value"]


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PHONE_CHARS = re.compile(r"[^0-9+()\-.\s]")


def clean_text(value: Any, max_len: int) -> str:
    if value is None:
        return ""
    text = _CONTROL_CHARS.sub("", str(value))
    text = text.replace("\r", " ").replace("\n", " ")
    return " ".join(text.split())[:max_len].strip()


def validate_join(
    name: Any,
    party_size: Any,
    phone: Any,
    notes: Any,
) -> tuple[str, int, str, str]:
    clean_name = clean_text(name, 60)
    if len(clean_name) < 2:
        raise QueueError(
            "Please enter your name (at least 2 characters).",
            code="invalid_name",
            field="name",
        )

    try:
        size = int(party_size)
    except (TypeError, ValueError):
        size = 1
    if size < 1 or size > 20:
        raise QueueError(
            "Party size must be between 1 and 20.",
            code="invalid_party_size",
            field="partySize",
        )

    clean_phone = clean_text(_PHONE_CHARS.sub("", str(phone or "")), 30)
    clean_notes = clean_text(notes, 120)
    return clean_name, size, clean_phone, clean_notes


def valid_idempotency_key(key: Any) -> str | None:
    if key is None:
        return None
    text = str(key).strip()
    if not text or len(text) > 120:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return None
    return text


# --------------------------------------------------------------------------
# Read helpers
# --------------------------------------------------------------------------


def ticket_label(num: int) -> str:
    return "Q-" + str(num)


def serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "ticket": ticket_label(row["ticket_num"]),
        "ticketNum": row["ticket_num"],
        "name": row["name"],
        "partySize": row["party_size"],
        "phone": row["phone"],
        "notes": row["notes"],
        "status": row["status"],
        "joinedAt": row["joined_at"],
        "calledAt": row["called_at"],
        "servedAt": row["served_at"],
        "skippedAt": row["skipped_at"],
    }


def get_row(conn: sqlite3.Connection, ticket_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM queue WHERE id = ?", (ticket_id,)
    ).fetchone()


def serialize_public_row(row: sqlite3.Row) -> dict[str, Any]:
    """Ticket data the holder of the secret token is allowed to see."""
    return {
        "id": row["id"],
        "ticket": ticket_label(row["ticket_num"]),
        "ticketNum": row["ticket_num"],
        "name": row["name"],
        "partySize": row["party_size"],
        "status": row["status"],
        "joinedAt": row["joined_at"],
        "calledAt": row["called_at"],
        "servedAt": row["served_at"],
        "skippedAt": row["skipped_at"],
    }



def waiting_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM queue WHERE status = 'waiting' "
        "ORDER BY joined_at ASC, ticket_num ASC"
    ).fetchall()


def serving_row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM queue WHERE status = 'serving' "
        "ORDER BY COALESCE(called_at, 0) ASC, joined_at ASC LIMIT 1"
    ).fetchone()


def active_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM queue WHERE status IN ('waiting','serving')"
    ).fetchone()
    return int(row["c"])


def position_of(conn: sqlite3.Connection, ticket_id: str) -> int | None:
    rows = waiting_rows(conn)
    for index, row in enumerate(rows):
        if row["id"] == ticket_id:
            return index + 1
    return None


def people_ahead(conn: sqlite3.Connection, row: sqlite3.Row) -> int | None:
    """Port of peopleAhead() from store.js."""
    if row["status"] == "serving":
        return 0
    if row["status"] != "waiting":
        return 0
    pos = position_of(conn, row["id"])
    if pos is None:
        return None
    serving = serving_row(conn)
    return (1 if serving else 0) + (pos - 1)


def avg_service_min(conn: sqlite3.Connection) -> float:
    try:
        return float(get_meta(conn, "avg_service_min", DEFAULT_AVG_SERVICE_MIN))
    except (TypeError, ValueError):
        return DEFAULT_AVG_SERVICE_MIN


def estimate_wait_min(conn: sqlite3.Connection, row: sqlite3.Row) -> int | None:
    """Port of estimateWaitMin() from store.js."""
    ahead = people_ahead(conn, row)
    if ahead is None:
        return None
    avg = avg_service_min(conn)
    serving = serving_row(conn)
    if serving is not None:
        elapsed = (now_ms() - (serving["called_at"] or now_ms())) / 60000.0
        remaining = max(0.5, avg - elapsed)
        if ahead == 0:
            return max(1, round(remaining))
        wait = remaining + (ahead - 1) * avg
    else:
        wait = ahead * avg
    return max(1, round(wait))


def estimated_wait_for_new(conn: sqlite3.Connection) -> int:
    """Same formula the join/display pages used for a brand new customer."""
    avg = avg_service_min(conn)
    serving = serving_row(conn)
    waiting = active_count(conn) - (1 if serving else 0)
    if serving is not None:
        elapsed = (now_ms() - (serving["called_at"] or now_ms())) / 60000.0
        remaining = max(0.5, avg - elapsed)
        wait = remaining + max(0, waiting) * avg
    else:
        wait = max(0, waiting) * avg
    return max(1, round(wait))


def get_service_samples(conn: sqlite3.Connection) -> list[float]:
    try:
        raw = get_meta(conn, "service_samples", "[]")
        data = json.loads(raw)
        if isinstance(data, list):
            return [float(x) for x in data if isinstance(x, (int, float))]
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return []


# --------------------------------------------------------------------------
# Queue mutations (port of store.js internals)
# --------------------------------------------------------------------------


def record_service_sample(conn: sqlite3.Connection, minutes: float) -> None:
    if not (0.2 < minutes < 120):
        return
    samples = get_service_samples(conn)
    samples.append(round(minutes, 1))
    samples = samples[-MAX_SAMPLES:]
    window = samples[-AVG_WINDOW:]
    avg = round(sum(window) / len(window), 1) if window else DEFAULT_AVG_SERVICE_MIN
    set_meta(conn, "service_samples", json.dumps(samples))
    set_meta(conn, "avg_service_min", avg)


def promote_next(conn: sqlite3.Connection, now: int) -> str | None:
    rows = waiting_rows(conn)
    if not rows:
        return None
    nxt = rows[0]
    conn.execute(
        "UPDATE queue SET status = 'serving', called_at = ? WHERE id = ?",
        (now, nxt["id"]),
    )
    return nxt["id"]


def call_next_internal(conn: sqlite3.Connection, now: int) -> str | None:
    serving = serving_row(conn)
    if serving is not None:
        conn.execute(
            "UPDATE queue SET status = 'served', served_at = ? WHERE id = ?",
            (now, serving["id"]),
        )
        if serving["called_at"]:
            record_service_sample(
                conn, (now - serving["called_at"]) / 60000.0
            )
    return promote_next(conn, now)


def mark_served_internal(conn: sqlite3.Connection, ticket_id: str, now: int) -> None:
    row = get_row(conn, ticket_id)
    if row is None:
        raise NotFound()
    conn.execute(
        "UPDATE queue SET status = 'served', served_at = ? WHERE id = ?",
        (now, ticket_id),
    )
    if row["called_at"]:
        record_service_sample(conn, (now - row["called_at"]) / 60000.0)
    if row["status"] == "serving":
        promote_next(conn, now)


def skip_internal(conn: sqlite3.Connection, ticket_id: str, now: int) -> None:
    row = get_row(conn, ticket_id)
    if row is None:
        raise NotFound()
    conn.execute(
        "UPDATE queue SET status = 'skipped', skipped_at = ? WHERE id = ?",
        (now, ticket_id),
    )
    if row["status"] == "serving":
        promote_next(conn, now)


def recall_internal(conn: sqlite3.Connection, ticket_id: str, now: int) -> None:
    row = get_row(conn, ticket_id)
    if row is None:
        raise NotFound()
    conn.execute(
        "UPDATE queue SET status = 'waiting', called_at = NULL, "
        "served_at = NULL, skipped_at = NULL, joined_at = ? WHERE id = ?",
        (now, ticket_id),
    )
    if serving_row(conn) is None:
        call_next_internal(conn, now)


def remove_internal(conn: sqlite3.Connection, ticket_id: str, now: int) -> None:
    row = get_row(conn, ticket_id)
    if row is None:
        raise NotFound()
    conn.execute("DELETE FROM queue WHERE id = ?", (ticket_id,))
    conn.execute("DELETE FROM idempotency WHERE ticket_id = ?", (ticket_id,))
    if row["status"] == "serving":
        promote_next(conn, now)


# --------------------------------------------------------------------------
# Public operations
# --------------------------------------------------------------------------


def join_customer(
    name: Any,
    party_size: Any = 1,
    phone: Any = "",
    notes: Any = "",
    idempotency_key: Any = None,
    max_queue_size: int = 200,
    service_name: str = "General Service",
    queue_slug: str = "main",
    base_url: str = "",
) -> dict[str, Any]:
    clean_name, size, clean_phone, clean_notes = validate_join(
        name, party_size, phone, notes
    )
    idem = valid_idempotency_key(idempotency_key)
    now = now_ms()

    conn = connect()
    try:
        with transaction(conn):
            # A retry with the same key must return the original ticket,
            # not create a second one. The token is rotated because only its
            # hash is stored at rest; the previous token was never received.
            if idem:
                existing = conn.execute(
                    "SELECT ticket_id FROM idempotency WHERE key = ?",
                    (idem,),
                ).fetchone()
                if existing is not None:
                    row = get_row(conn, existing["ticket_id"])
                    if row is not None:
                        fresh_token = secrets.token_urlsafe(32)
                        fresh_hash = sha256(
                            fresh_token.encode("utf-8")
                        ).hexdigest()
                        conn.execute(
                            "UPDATE queue SET token_hash = ? WHERE id = ?",
                            (fresh_hash, row["id"]),
                        )
                        conn.execute(
                            "UPDATE idempotency SET token_hash = ? "
                            "WHERE key = ?",
                            (fresh_hash, idem),
                        )
                        result = build_ticket_response(
                            conn, row, service_name, queue_slug, base_url
                        )
                        result["token"] = fresh_token
                        result["id"] = row["id"]
                        result["replayed"] = True
                        return result
                    # The ticket behind this key no longer exists (for example
                    # it was removed from the dashboard). Drop the orphaned
                    # key and assign a fresh ticket instead of failing.
                    conn.execute(
                        "DELETE FROM idempotency WHERE key = ?", (idem,)
                    )

            if active_count(conn) >= max_queue_size:
                raise QueueError(
                    "The queue is full right now. Please try again later.",
                    code="queue_full",
                    status=503,
                )

            num = int(get_meta(conn, "next_ticket", TICKET_START))
            set_meta(conn, "next_ticket", num + 1)

            ticket_id = uuid.uuid4().hex
            token = secrets.token_urlsafe(32)
            token_hash = sha256(token.encode("utf-8")).hexdigest()

            conn.execute(
                "INSERT INTO queue"
                "(id, ticket_num, name, party_size, phone, notes, status, "
                " joined_at, called_at, served_at, skipped_at, token_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?, NULL, NULL, NULL, ?)",
                (
                    ticket_id,
                    num,
                    clean_name,
                    size,
                    clean_phone,
                    clean_notes,
                    now,
                    token_hash,
                ),
            )

            # Preserve original behaviour: if nobody is serving, call the
            # first waiting ticket (which is this one).
            if serving_row(conn) is None:
                call_next_internal(conn, now)

            if idem:
                conn.execute(
                    "INSERT INTO idempotency(key, ticket_id, token_hash, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (idem, ticket_id, token_hash, now),
                )

        row = get_row(conn, ticket_id)
        result = build_ticket_response(
            conn, row, service_name, queue_slug, base_url
        )
        result["token"] = token
        result["id"] = ticket_id
        return result
    finally:
        conn.close()


def build_ticket_response(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    service_name: str,
    queue_slug: str,
    base_url: str,
) -> dict[str, Any]:
    ahead = people_ahead(conn, row)
    serving = serving_row(conn)
    return {
        "ok": True,
        "ticket": ticket_label(row["ticket_num"]),
        "queueNumber": row["ticket_num"],
        "position": position_of(conn, row["id"]),
        "peopleAhead": ahead,
        "estimatedWaitMin": estimate_wait_min(conn, row),
        "status": row["status"],
        "name": row["name"],
        "partySize": row["party_size"],
        "joinedAt": row["joined_at"],
        "nowServing": (
            {"ticket": ticket_label(serving["ticket_num"]),
             "calledAt": serving["called_at"]}
            if serving else None
        ),
        "waitingCount": max(0, active_count(conn) - (1 if serving else 0)),
        "avgServiceMin": avg_service_min(conn),
        "serviceName": service_name,
        "queueSlug": queue_slug,
        "joinUrl": join_url(base_url, queue_slug),
    }


def get_ticket_public(
    ticket_id: str,
    token: str,
    service_name: str = "General Service",
) -> dict[str, Any]:
    if not ticket_id or not token:
        raise NotFound("Ticket not found or access link is invalid.")
    token_hash = sha256(token.encode("utf-8")).hexdigest()
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM queue WHERE id = ? AND token_hash = ?",
            (ticket_id, token_hash),
        ).fetchone()
        if row is None:
            raise NotFound("Ticket not found or access link is invalid.")

        serving = serving_row(conn)
        feedback = conn.execute(
            "SELECT rating, comment, created_at FROM feedback "
            "WHERE ticket_id = ? ORDER BY id DESC LIMIT 1",
            (ticket_id,),
        ).fetchone()

        return {
            "ticket": serialize_public_row(row),
            "position": position_of(conn, row["id"]),
            "peopleAhead": people_ahead(conn, row),
            "estimatedWaitMin": estimate_wait_min(conn, row),
            "nowServing": (
                {"ticket": ticket_label(serving["ticket_num"]),
                 "calledAt": serving["called_at"]}
                if serving else None
            ),
            "waitingCount": max(0, active_count(conn) - (1 if serving else 0)),
            "avgServiceMin": avg_service_min(conn),
            "serviceName": service_name,
            "feedback": (
                {
                    "rating": feedback["rating"],
                    "comment": feedback["comment"],
                    "createdAt": feedback["created_at"],
                }
                if feedback else None
            ),
        }
    finally:
        conn.close()


def leave_queue(ticket_id: str, token: str) -> dict[str, Any]:
    if not ticket_id or not token:
        raise NotFound("Ticket not found or access link is invalid.")
    token_hash = sha256(token.encode("utf-8")).hexdigest()
    conn = connect()
    try:
        with transaction(conn):
            row = conn.execute(
                "SELECT * FROM queue WHERE id = ? AND token_hash = ?",
                (ticket_id, token_hash),
            ).fetchone()
            if row is None:
                raise NotFound("Ticket not found or access link is invalid.")
            remove_internal(conn, ticket_id, now_ms())
        return {"ok": True}
    finally:
        conn.close()


def add_feedback(
    ticket_id: str, token: str, rating: Any, comment: Any
) -> dict[str, Any]:
    if not ticket_id or not token:
        raise NotFound("Ticket not found or access link is invalid.")
    rating_value = str(rating or "").strip().lower()
    if rating_value not in {"good", "ok", "poor"}:
        raise QueueError(
            "Please choose a valid rating.",
            code="invalid_rating",
            field="rating",
        )
    clean_comment = clean_text(comment, 200)
    token_hash = sha256(token.encode("utf-8")).hexdigest()

    conn = connect()
    try:
        with transaction(conn):
            row = conn.execute(
                "SELECT ticket_num FROM queue WHERE id = ? AND token_hash = ?",
                (ticket_id, token_hash),
            ).fetchone()
            if row is None:
                raise NotFound("Ticket not found or access link is invalid.")
            conn.execute(
                "INSERT INTO feedback(ticket_id, ticket, rating, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    ticket_id,
                    ticket_label(row["ticket_num"]),
                    rating_value,
                    clean_comment,
                    now_ms(),
                ),
            )
        return {"ok": True}
    finally:
        conn.close()


def get_public_status(
    service_name: str,
    queue_slug: str,
    base_url: str,
    max_queue_size: int,
) -> dict[str, Any]:
    conn = connect()
    try:
        serving = serving_row(conn)
        waiting = waiting_rows(conn)
        active = active_count(conn)
        return {
            "serviceName": service_name,
            "queueSlug": queue_slug,
            "baseUrl": base_url,
            "joinUrl": join_url(base_url, queue_slug),
            "isLocalhost": is_local_url(base_url),
            "nowServing": (
                {
                    "ticket": ticket_label(serving["ticket_num"]),
                    "calledAt": serving["called_at"],
                }
                if serving else None
            ),
            "waitingCount": len(waiting),
            "avgServiceMin": avg_service_min(conn),
            "estimatedWaitForNew": estimated_wait_for_new(conn),
            "nextTickets": [
                {
                    "ticket": ticket_label(r["ticket_num"]),
                    "joinedAt": r["joined_at"],
                }
                for r in waiting[:6]
            ],
            "activeCount": active,
            "maxQueueSize": max_queue_size,
            "queueFull": active >= max_queue_size,
        }
    finally:
        conn.close()


def get_full_state(service_name: str = "General Service") -> dict[str, Any]:
    """Return the same shape the original store.js kept in localStorage."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM queue ORDER BY joined_at ASC, ticket_num ASC"
        ).fetchall()
        serving = serving_row(conn)
        occ = conn.execute(
            "SELECT * FROM occupancy WHERE id = 1"
        ).fetchone()
        return {
            "nextTicket": int(get_meta(conn, "next_ticket", TICKET_START)),
            "avgServiceMin": avg_service_min(conn),
            "serviceSamples": get_service_samples(conn),
            "queue": [serialize_row(r) for r in rows],
            "currentlyServing": serving["id"] if serving else None,
            "occupancy": {
                "physicalCount": int(occ["physical_count"]) if occ else 0,
                "lastUpdated": occ["last_updated"] if occ else None,
                "source": occ["source"] if occ else "manual",
            },
            "settings": {
                "serviceName": service_name,
                "notifyNearFront": 2,
            },
        }
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Admin operations
# --------------------------------------------------------------------------


def admin_call_next(service_name: str) -> dict[str, Any]:
    conn = connect()
    try:
        with transaction(conn):
            call_next_internal(conn, now_ms())
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_serve(ticket_id: str, service_name: str) -> dict[str, Any]:
    conn = connect()
    try:
        with transaction(conn):
            mark_served_internal(conn, ticket_id, now_ms())
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_skip(ticket_id: str, service_name: str) -> dict[str, Any]:
    conn = connect()
    try:
        with transaction(conn):
            skip_internal(conn, ticket_id, now_ms())
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_recall(ticket_id: str, service_name: str) -> dict[str, Any]:
    conn = connect()
    try:
        with transaction(conn):
            recall_internal(conn, ticket_id, now_ms())
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_remove(ticket_id: str, service_name: str) -> dict[str, Any]:
    conn = connect()
    try:
        with transaction(conn):
            remove_internal(conn, ticket_id, now_ms())
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_set_occupancy(count: Any, source: Any, service_name: str) -> dict[str, Any]:
    try:
        value = int(count)
    except (TypeError, ValueError):
        raise QueueError("Occupancy count must be a number.", code="invalid_count")
    value = max(0, min(500, value))
    src = "camera" if str(source).lower() == "camera" else "manual"
    conn = connect()
    try:
        with transaction(conn):
            conn.execute(
                "UPDATE occupancy SET physical_count = ?, last_updated = ?, "
                "source = ? WHERE id = 1",
                (value, now_ms(), src),
            )
    finally:
        conn.close()
    return get_full_state(service_name)


def admin_reset(demo: bool, service_name: str) -> dict[str, Any]:
    """Clear the queue. Optionally seed the original demo data."""
    conn = connect()
    try:
        with transaction(conn):
            conn.execute("DELETE FROM queue")
            conn.execute("DELETE FROM idempotency")
            conn.execute("DELETE FROM feedback")
            set_meta(conn, "next_ticket", TICKET_START)
            set_meta(conn, "avg_service_min", DEFAULT_AVG_SERVICE_MIN)
            set_meta(conn, "service_samples", "[]")
            conn.execute(
                "UPDATE occupancy SET physical_count = 0, last_updated = NULL, "
                "source = 'manual' WHERE id = 1"
            )

            if demo:
                now = now_ms()
                names = ["Alex", "Maria", "Sam", "Jordan", "Priya"]
                parties = [1, 2, 1, 1, 3]
                for index, name in enumerate(names):
                    num = TICKET_START + index
                    joined_at = now - (len(names) - index) * 5 * 60000
                    status = "serving" if index == 0 else "waiting"
                    called_at = now - 2 * 60000 if index == 0 else None
                    conn.execute(
                        "INSERT INTO queue"
                        "(id, ticket_num, name, party_size, phone, notes, status, "
                        " joined_at, called_at, served_at, skipped_at, token_hash) "
                        "VALUES (?, ?, ?, ?, '', '', ?, ?, ?, NULL, NULL, ?)",
                        (
                            "demo_" + uuid.uuid4().hex[:12],
                            num,
                            name,
                            parties[index],
                            status,
                            joined_at,
                            called_at,
                            # Demo tickets are managed by staff and are not
                            # accessible through the public ticket token.
                            sha256(secrets.token_bytes(16)).hexdigest(),
                        ),
                    )
                set_meta(conn, "next_ticket", TICKET_START + len(names))
                set_meta(conn, "avg_service_min", "4.1")
                set_meta(conn, "service_samples", json.dumps([3.5, 4.2, 5.0, 3.8]))
                conn.execute(
                    "UPDATE occupancy SET physical_count = 5, last_updated = ?, "
                    "source = 'camera' WHERE id = 1",
                    (now,),
                )
    finally:
        conn.close()
    return get_full_state(service_name)


# --------------------------------------------------------------------------
# URL helpers
# --------------------------------------------------------------------------


def is_local_url(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(
        ".local"
    )


def join_url(base_url: str, queue_slug: str) -> str:
    from urllib.parse import quote

    base = (base_url or "").rstrip("/")
    return f"{base}/join?q={quote(queue_slug)}"
