"""ASGI entrypoint for Vercel Services FastAPI deployment."""

from __future__ import annotations

from app.main import create_app

app = create_app()
