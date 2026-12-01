"""Application factory and same-origin dashboard hosting."""

import asyncio
import logging
from collections.abc import AsyncIterator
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

    def __init__(self, app: ASGIApp, maximum: int = 512 * 1024) -> None:
        self.app = app
        self.maximum = maximum

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        buffered_messages: list[Message] = []
        body_size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body_size += len(message.get("body", b""))
            if body_size > self.maximum:
                response = JSONResponse({"detail": "Request body exceeds 512 KiB"}, status_code=413)
                await response(scope, receive, send)
                return
            buffered_messages.append(message)
            if not message.get("more_body", False):
                break

        pending_messages = iter(buffered_messages)

        async def replay_body() -> Message:
            message = next(pending_messages, None)
            if message is not None:
                return message
            return await receive()

        await self.app(scope, replay_body, send)


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or Settings()
    database = db or Database(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not settings.admin_token:
            raise RuntimeError(
                "Set EVENTRELAY_ADMIN_TOKEN to a random secret of at least "
                "24 characters before starting EventRelay"
            )
        await database.create_schema()
        stop = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None
        if settings.embedded_worker:
            from .worker import run_worker

            worker_task = asyncio.create_task(
                run_worker(database, settings, stop), name="eventrelay-worker"
            )
        try:
            yield
        finally:
            stop.set()
            if worker_task is not None:
                try:
                    await asyncio.wait_for(
                        asyncio.shield(worker_task), timeout=settings.request_timeout + 5
                    )
                except TimeoutError:
                    worker_task.cancel()
                    await asyncio.gather(worker_task, return_exceptions=True)
                except Exception:
                    logger.exception("Embedded worker stopped unexpectedly")
            if db is None:
                await database.close()

    app = FastAPI(
        title="EventRelay",
        version="0.1.0",
        description="Reliable webhook delivery with durable state, retry control and delivery diagnostics.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = database
    app.add_middleware(RequestBodyLimit)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Content-Type", "X-Admin-Token", "X-API-Key", "Idempotency-Key"],
        )
    app.include_router(router)
    frontend_dist = Path(settings.frontend_dist).resolve()
    index_path = frontend_dist / "index.html"
    if (frontend_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    async def dashboard():
        if index_path.is_file():
            return FileResponse(index_path)
        return {
            "name": "EventRelay",
            "docs": "/docs",
            "dashboard": "Build frontend with npm run build, or run the Vite development server.",
        }

    @app.get("/{path:path}", include_in_schema=False)
    async def spa_fallback(path: str) -> FileResponse:
        if path.startswith(("api/", "health/", "demo/", "metrics", "assets/")):
            raise HTTPException(404, "Not found")
        file_path = (frontend_dist / path).resolve()
        if file_path.is_relative_to(frontend_dist) and file_path.is_file():
            return FileResponse(file_path)
        if index_path.is_file():
            return FileResponse(index_path)
        raise HTTPException(404, "Dashboard is not built")

    return app


app = create_app()
