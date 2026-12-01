"""Application factory and same-origin dashboard hosting."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .api import router
from .config import Settings
from .db import Database

logger = logging.getLogger(__name__)


class RequestBodyLimit:
    """Reject oversized streams before JSON parsing, even without Content-Length."""

    def __init__(self, app: ASGIApp, maximum: int = 512 * 1024):
        self.app, self.maximum = app, maximum

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        buffered: list[Message] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > self.maximum:
                await JSONResponse({"detail": "Request body exceeds 512 KiB"}, status_code=413)(scope, receive, send)
                return
            buffered.append(message)
            if not message.get("more_body", False):
                break

        messages = iter(buffered)

        async def replay_body() -> Message:
            message = next(messages, None)
            return message if message is not None else await receive()

        await self.app(scope, replay_body, send)


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or Settings()
    database = db or Database(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not settings.admin_token:
            raise RuntimeError("Set EVENTRELAY_ADMIN_TOKEN to a random secret of at least 24 characters before starting EventRelay")
        await database.create_schema()
        stop = asyncio.Event()
        task = None
        if settings.embedded_worker:
            from .worker import run_worker

            task = asyncio.create_task(run_worker(database, settings, stop), name="eventrelay-worker")
        try:
            yield
        finally:
            stop.set()
            if task:
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=settings.request_timeout + 5)
                except TimeoutError:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                except Exception:
                    logger.exception("Embedded worker stopped unexpectedly")
            if db is None:
                await database.close()

    app = FastAPI(
        title="EventRelay", version="0.1.0",
        description="Reliable webhook delivery with durable state, retry control and delivery diagnostics.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = database
    app.add_middleware(RequestBodyLimit)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Content-Type", "X-Admin-Token", "X-API-Key", "Idempotency-Key"],
        )
    app.include_router(router)
    dist = Path(settings.frontend_dist).resolve()
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    async def dashboard():
        if (dist / "index.html").is_file():
            return FileResponse(dist / "index.html")
        return {
            "name": "EventRelay", "docs": "/docs",
            "dashboard": "Build frontend with npm run build, or run the Vite development server.",
        }

    @app.get("/{path:path}", include_in_schema=False)
    async def spa_fallback(path: str):
        if path.startswith(("api/", "health/", "demo/", "metrics", "assets/")):
            raise HTTPException(404, "Not found")
        file_path = (dist / path).resolve()
        if file_path.is_relative_to(dist) and file_path.is_file():
            return FileResponse(file_path)
        if (dist / "index.html").is_file():
            return FileResponse(dist / "index.html")
        raise HTTPException(404, "Dashboard is not built")

    return app


app = create_app()
