"""ASGI entrypoint for Vercel Services FastAPI deployment."""

from __future__ import annotations

try:
    from backend.app.main import app
except ModuleNotFoundError:
    from app.main import app  # type: ignore[no-redef]

__all__ = ["app"]
