import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from eventrelay import main as main_module
from eventrelay.config import Settings
from eventrelay.db import Database
from eventrelay.main import RequestBodyLimit, create_app

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH"])
async def test_body_limit_replays_chunks_at_limit_and_preserves_disconnect(method):
    messages = [
        {"type": "http.request", "body": b"abc", "more_body": True},
        {"type": "http.request", "body": b"de", "more_body": False},
        {"type": "http.disconnect"},
    ]
    receive = AsyncMock(side_effect=messages)
    received = []

    async def application(scope, receive, send):
        for _ in messages:
            received.append(await receive())

    await RequestBodyLimit(application, maximum=5)(
        {"type": "http", "method": method}, receive, AsyncMock()
    )

    assert received == messages


async def test_body_limit_rejects_oversized_stream_before_calling_application():
    application = AsyncMock()
    receive = AsyncMock(
        side_effect=[
            {"type": "http.request", "body": b"abc", "more_body": True},
            {"type": "http.request", "body": b"def", "more_body": True},
        ]
    )
    send = AsyncMock()

    await RequestBodyLimit(application, maximum=5)(
        {"type": "http", "method": "POST", "headers": []}, receive, send
    )

    application.assert_not_awaited()
    assert send.await_args_list[0].args[0]["status"] == 413


async def test_body_limit_does_not_forward_an_interrupted_body():
    application = AsyncMock()
    receive = AsyncMock(
        side_effect=[
            {"type": "http.request", "body": b"abc", "more_body": True},
            {"type": "http.disconnect"},
        ]
    )
    send = AsyncMock()

    await RequestBodyLimit(application)({"type": "http", "method": "POST"}, receive, send)

    application.assert_not_awaited()
    send.assert_not_awaited()


@pytest.mark.parametrize("scope", [{"type": "http", "method": "GET"}, {"type": "websocket"}])
async def test_body_limit_passes_other_requests_through(scope):
    application = AsyncMock()
    receive = AsyncMock()
    send = AsyncMock()

    await RequestBodyLimit(application)(scope, receive, send)

    application.assert_awaited_once_with(scope, receive, send)
    receive.assert_not_awaited()


@pytest.mark.parametrize("injected_database", [False, True])
async def test_lifespan_closes_only_its_own_database(monkeypatch, injected_database):
    database = Mock(spec=Database)
    monkeypatch.setattr(main_module, "Database", Mock(return_value=database))
    settings = Settings(_env_file=None, admin_token="test-administrator-token-32-characters")
    app = create_app(settings, database if injected_database else None)

    async with app.router.lifespan_context(app):
        database.create_schema.assert_awaited_once_with()

    if injected_database:
        database.close.assert_not_awaited()
    else:
        database.close.assert_awaited_once_with()


async def test_lifespan_stops_the_embedded_worker(monkeypatch):
    database = Mock(spec=Database)
    settings = Settings(
        _env_file=None, admin_token="test-administrator-token-32-characters", embedded_worker=True
    )
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def worker(db, worker_settings, stop):
        assert db is database and worker_settings is settings
        started.set()
        await stop.wait()
        stopped.set()

    monkeypatch.setattr("eventrelay.worker.run_worker", worker)
    app = create_app(settings, database)

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(started.wait(), timeout=1)

    assert stopped.is_set()
    database.close.assert_not_awaited()


async def test_dashboard_detects_index_created_after_application_start(harness_factory, tmp_path):
    frontend = tmp_path / "frontend"
    async with harness_factory(frontend_dist=str(frontend)) as harness:
        assert (await harness.client.get("/")).json()["name"] == "EventRelay"
        frontend.mkdir()
        (frontend / "index.html").write_text("<html>EventRelay</html>", encoding="utf-8")

        for route in ["/", "/deliveries"]:
            response = await harness.client.get(route)
            assert response.status_code == 200
            assert response.text == "<html>EventRelay</html>"
        assert (await harness.client.get("/api/v1/missing")).status_code == 404
