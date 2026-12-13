from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.api import admin, chat, events, read, registry, system
from app.config import get_settings
from app.db import SessionLocal, get_engine
from app.errors import ApiError, install_error_handlers
from app.logging_setup import configure_logging
from app.services import analyze_recent, apply_retention
from app.sse import broker

log = logging.getLogger("afr")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' "
                               "'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


async def _periodic(name: str, interval: float, fn) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            result = await run_in_threadpool(_with_session, fn)
            if result:
                log.info(f"{name} completed", extra={"job": name, "result": str(result)})
        except Exception as exc:  # keep the loop alive; DB may be temporarily down
            log.warning(f"{name} failed", extra={"job": name, "error_type": type(exc).__name__})


def _with_session(fn):
    db = SessionLocal()
    try:
        return fn(db, get_settings())
    finally:
        db.close()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    s = get_settings()
    broker.bind_loop(asyncio.get_running_loop())
    tasks = []
    if s.detection_enabled:
        tasks.append(asyncio.create_task(_periodic("detection", s.detection_interval_s,
                                                   analyze_recent)))
    tasks.append(asyncio.create_task(_periodic("retention", s.retention_interval_s,
                                               apply_retention)))
    log.info("startup", extra={"environment": s.environment})
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        get_engine().dispose()
        log.info("shutdown complete")


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level)
    app = FastAPI(title="Crown Counsel", version="0.2.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    install_error_handlers(app)
    origins = [o.strip() for o in s.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Accept"],
            max_age=600,
        )

    @app.middleware("http")
    async def headers(request: Request, call_next) -> Response:
        try:
            resp = await call_next(request)
        except ApiError:
            raise
        for k, v in SECURITY_HEADERS.items():
            if request.url.path.startswith("/api/docs") and k == "Content-Security-Policy":
                continue  # Swagger UI loads assets from a CDN
            resp.headers.setdefault(k, v)
        return resp

    app.include_router(system.router)
    app.include_router(events.router)
    app.include_router(read.router)
    app.include_router(admin.router)
    app.include_router(registry.router)
    app.include_router(chat.router)

    if s.frontend_dist:
        dist = Path(s.frontend_dist).resolve()
        if not (dist / "index.html").is_file():
            raise RuntimeError(f"AFR_FRONTEND_DIST={dist} has no index.html")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise ApiError(404, "not_found", "not found")
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and dist in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
