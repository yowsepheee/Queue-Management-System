"""Vercel serverless entry point for Smart Queue."""

from pathlib import Path
import sys

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app import app  # noqa: E402

# Vercel's Python runtime imports this module as the WSGI application.
app = app
