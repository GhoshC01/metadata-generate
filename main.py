"""Backward-compatible entrypoint.

Prefer: uvicorn app.main:app --host 127.0.0.1 --port 5005
"""

from app.main import app

__all__ = ["app"]
