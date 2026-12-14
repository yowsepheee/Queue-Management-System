"""One-time migration from the local SQLite queue database to Supabase.

Run this on your laptop, not on Vercel:

    python -m pip install -r requirements.txt
    $env:DATABASE_URL = "postgresql://..."; python supabase/migrate_sqlite_to_postgres.py

The destination schema must already exist (run supabase/schema.sql first).
The migration is transactional; it rolls back completely if any row fails.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

import queue_logic as ql  # noqa: E402


TABLES = ("meta", "queue", "occupancy", "idempotency", "feedback")


def sqlite_source_path() -> Path:
    raw = os.environ.get("DATABASE_PATH", "").strip()
    path = Path(raw) if raw else Path("instance/queue.db")
    if not path.is_absolute():
        path = PROJECT_DIR / path
    return path


def main() -> int:
    source = sqlite_source_path()
    if not source.exists():
        print(f"SQLite source not found: {source}")
        return 1
    if not ql.uses_postgres():
        print("Set DATABASE_URL to the Supabase PostgreSQL connection string.")
        return 1

    try:
        import psycopg
    except ImportError:
        print("Install dependencies first: python -m pip install -r requirements.txt")
        return 1

    src = sqlite3.connect(str(source))
    src.row_factory = sqlite3.Row
    try:
        dst = psycopg.connect(
            ql.get_database_url(), autocommit=False, connect_timeout=10,
            prepare_threshold=None,
        )
    except Exception as exc:  # noqa: BLE001 - show connection problems clearly
        src.close()
        print(f"Could not connect to PostgreSQL: {exc}")
        return 1
    try:
        with dst.cursor() as cursor:
            for table in TABLES:
                cursor.execute(f"TRUNCATE TABLE {table} RESTART IDENTITY CASCADE")
                rows = src.execute(f"SELECT * FROM {table}").fetchall()
                if not rows:
                    continue
                columns = list(rows[0].keys())
                names = ", ".join(columns)
                marks = ", ".join("%s" for _ in columns)
                cursor.executemany(
                    f"INSERT INTO {table} ({names}) VALUES ({marks})",
                    [tuple(row[name] for name in columns) for row in rows],
                )
                print(f"Migrated {len(rows)} row(s) into {table}")
        dst.commit()
        print("Migration complete. Queue data now lives in Supabase.")
        return 0
    except Exception as exc:  # noqa: BLE001 - report exact migration failure
        dst.rollback()
        print(f"Migration failed and was rolled back: {exc}")
        return 1
    finally:
        src.close()
        dst.close()


if __name__ == "__main__":
    raise SystemExit(main())
