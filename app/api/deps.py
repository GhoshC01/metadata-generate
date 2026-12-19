"""FastAPI dependencies."""

from __future__ import annotations

import secrets

from fastapi import Header, HTTPException

from app.config import Settings, get_settings


def require_api_key(
    x_api_key: str = Header(default="", alias="X-API-Key"),
    settings: Settings | None = None,
) -> None:
    settings = settings or get_settings()
    expected = settings.api_key or ""
    if not expected:
        raise HTTPException(
            status_code=500,
            detail="API_KEY is not configured on the server",
        )
    provided = x_api_key or ""
    if len(provided) != len(expected) or not secrets.compare_digest(
        expected.encode("utf-8"), provided.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid API key")
