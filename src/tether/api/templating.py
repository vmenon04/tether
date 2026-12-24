"""Jinja2 environment for the server-rendered pages."""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path

from fastapi.templating import Jinja2Templates

STATIC = Path(__file__).parent / "static"


@cache
def asset(name: str) -> str:
    """A static file's URL with a hash of its contents, so a cache in front of the app
    (Cloudflare, the browser) fetches it again when it changes."""
    digest = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["asset"] = asset
