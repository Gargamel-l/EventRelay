"""Isolated API/database fixtures; outbound HTTP is mocked by individual tests."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from eventrelay.config import Settings
from eventrelay.db import Database
from eventrelay.main import create_app

ADMIN_TOKEN = "test-administrator-token-32-characters"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Harness:
    app: FastAPI
    client: httpx.AsyncClient
    db: Database
    settings: Settings

    @property
    def admin(self) -> dict[str, str]:
        return {"X-Admin-Token": self.settings.admin_token}

    async def project(self, name: str = "Test project") -> dict[str, Any]:
        response = await self.client.post(
            "/api/v1/projects", headers=self.admin, json={"name": name}
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def endpoint(self, project_id: str, **overrides: Any) -> dict[str, Any]:
        data = {
            "project_id": project_id,
            "name": "Test receiver",
            "url": "http://127.0.0.1:9800/hook",
            "event_types": ["*"],
            "rate_limit_per_second": 100,
            **overrides,
        }
        response = await self.client.post("/api/v1/endpoints", headers=self.admin, json=data)
        assert response.status_code == 201, response.text
        return response.json()

    async def publish(self, project_id: str, **overrides: Any) -> httpx.Response:
        data = {
            "project_id": project_id,
            "event_type": "order.created",
            "payload": {"order_id": "order-123"},
            **overrides,
        }
        return await self.client.post("/api/v1/events", headers=self.admin, json=data)

    async def deliveries(self, project_id: str) -> list[dict[str, Any]]:
        response = await self.client.get(
            "/api/v1/deliveries", params={"project_id": project_id}, headers=self.admin
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def pending(
        self, **endpoint_options: Any
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
        project = await self.project()
        endpoint = await self.endpoint(project["id"], **endpoint_options)
        response = await self.publish(project["id"])
        assert response.status_code == 202, response.text
        delivery = (await self.deliveries(project["id"]))[0]
        return project, endpoint, response.json()["event"], delivery


@pytest.fixture
def harness_factory(tmp_path: Path):
    @asynccontextmanager
    async def factory(**overrides: Any) -> AsyncIterator[Harness]:
        database_path = tmp_path / f"{uuid4().hex}.db"
        settings = Settings(
            _env_file=None,
            **{
                "database_url": f"sqlite+aiosqlite:///{database_path.as_posix()}",
                "admin_token": ADMIN_TOKEN,
                "allow_private_urls": True,
                "demo_mode": False,
                "embedded_worker": False,
                "rabbitmq_url": "",
                "retry_base_seconds": 0.05,
                "request_timeout": 0.2,
                "max_attempts": 2,
                **overrides,
            },
        )
        db = Database(settings)
        app = create_app(settings, db)
        try:
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as client:
                    yield Harness(app, client, db, settings)
        finally:
            await db.close()

    return factory


@pytest.fixture
async def harness(harness_factory) -> AsyncIterator[Harness]:
    async with harness_factory() as instance:
        yield instance


@pytest.fixture
async def postgres_harness() -> AsyncIterator[Harness]:
    """Use a unique schema, never drop or truncate the caller's existing tables."""
    database_url = os.environ.get("EVENTRELAY_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("Set EVENTRELAY_TEST_POSTGRES_URL for real PostgreSQL integration tests")
    database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    schema_name = "eventrelay_test_" + uuid4().hex
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        admin_token=ADMIN_TOKEN,
        allow_private_urls=True,
        demo_mode=False,
        embedded_worker=False,
        rabbitmq_url="",
        retry_base_seconds=0.05,
        request_timeout=0.2,
        max_attempts=2,
    )
    db = Database(settings)
    original_engine = db.engine
    async with original_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    db.engine = original_engine.execution_options(schema_translate_map={None: schema_name})
    db.sessions = async_sessionmaker(db.engine, expire_on_commit=False)
    app = create_app(settings, db)
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                yield Harness(app, client, db, settings)
    finally:
        async with original_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema_name}" CASCADE'))
        await db.close()
