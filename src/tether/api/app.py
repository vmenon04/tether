"""FastAPI application factory. The api process serves pages and reads the database only."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles

from tether.api.routes import health, status
from tether.config import Settings, get_settings
from tether.db import SessionFactory, make_engine, make_session_factory
from tether.log import configure_logging


def create_app(
    settings: Settings | None = None, session_factory: SessionFactory | None = None
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if session_factory is not None:
            app.state.session_factory = session_factory
            yield
            return
        configure_logging(settings.log_level)
        engine = make_engine(settings.db_url)
        app.state.session_factory = make_session_factory(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="tether", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    if settings.hosts:
        # Stops a website that points its own name at this server from reading the pages
        # through a visitor's browser (DNS rebinding).
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts, www_redirect=False)
    app.include_router(health.router)
    app.include_router(status.router)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    return app
