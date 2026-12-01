"""Outbox transactions are tested without a broker; real transport is opt-in."""

import asyncio
import os
import time
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

from eventrelay.broker import Broker, dispatch_outbox
from eventrelay.delivery import process_one
from eventrelay.models import Attempt, Delivery, Outbox

pytestmark = pytest.mark.anyio


class RecordingBroker:
    def __init__(self, fail_at: int | None = None) -> None:
        self.published: list[str] = []
        self.fail_at = fail_at

    async def publish(self, delivery_id: str) -> None:
        self.published.append(delivery_id)
        if len(self.published) == self.fail_at:
            raise ConnectionError("Synthetic publisher confirm failure")


async def test_uncertain_publish_does_not_mark_outbox_sent_and_is_safe_to_repeat(harness):
    project = await harness.project()
    await harness.endpoint(project["id"], name="First")
    await harness.endpoint(project["id"], name="Second")
    assert (await harness.publish(project["id"])).status_code == 202
    failed_broker = RecordingBroker(fail_at=2)
    with pytest.raises(ConnectionError):
        await dispatch_outbox(harness.db, failed_broker)
    async with harness.db.sessions() as session:
        outbox_rows = (await session.scalars(select(Outbox))).all()
        assert len(outbox_rows) == 2 and all(row.sent_at is None for row in outbox_rows)
    recovered_broker = RecordingBroker()
    assert await dispatch_outbox(harness.db, recovered_broker) == 2
    assert set(recovered_broker.published) == set(failed_broker.published)
    assert await dispatch_outbox(harness.db, recovered_broker) == 0
    # Duplicate wake-ups must not repeat the HTTP request after a lost confirm.
    calls = []

    async def receive(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers["X-EventRelay-Delivery"])
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        for delivery_id in failed_broker.published + recovered_broker.published:
            await process_one(harness.db, harness.settings, delivery_id, client)
    assert sorted(calls) == sorted(recovered_broker.published)


async def test_outbox_does_not_publish_future_or_terminal_work(harness):
    _, _, _, delivery = await harness.pending()
    broker = RecordingBroker()
    async with harness.db.sessions() as session, session.begin():
        await session.execute(
            update(Outbox)
            .where(Outbox.delivery_id == delivery["id"])
            .values(available_at=time.time() + 60)
        )
    assert await dispatch_outbox(harness.db, broker) == 0
    async with harness.db.sessions() as session, session.begin():
        await session.execute(
            update(Outbox)
            .where(Outbox.delivery_id == delivery["id"])
            .values(available_at=time.time() - 1)
        )
        await session.execute(
            update(Delivery).where(Delivery.id == delivery["id"]).values(status="dead")
        )
    assert await dispatch_outbox(harness.db, broker) == 0
    assert broker.published == []


async def test_postgres_concurrent_duplicate_wakeups_have_one_claim(postgres_harness):
    harness = postgres_harness
    _, _, _, delivery = await harness.pending()
    calls = []

    async def receive(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(0.03)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        results = await asyncio.gather(
            *(process_one(harness.db, harness.settings, delivery["id"], client) for _ in range(12))
        )
    assert results.count(True) == len(calls) == 1
    async with harness.db.sessions() as session:
        current = await session.get(Delivery, delivery["id"])
        assert current.status == "succeeded" and current.attempts == 1
        attempts = (await session.scalars(select(Attempt))).all()
        assert len(attempts) == 1 and attempts[0].number == 1


async def test_real_postgres_outbox_rabbitmq_confirm_delivery_roundtrip(
    postgres_harness, monkeypatch
):
    url = os.environ.get("EVENTRELAY_TEST_RABBITMQ_URL")
    if not url:
        pytest.skip("Set EVENTRELAY_TEST_RABBITMQ_URL for real RabbitMQ integration tests")
    pytest.importorskip("aio_pika")
    from eventrelay import broker as broker_module

    # Never purge an existing application queue: each test owns one fresh queue.
    monkeypatch.setattr(broker_module, "QUEUE_NAME", "eventrelay.tests." + uuid4().hex)
    harness = postgres_harness
    _, _, event, delivery = await harness.pending()
    broker = Broker(url)
    try:
        await broker.open()
        assert await dispatch_outbox(harness.db, broker) == 1
        message = await broker.queue.get(timeout=5, fail=True)
        assert message.body.decode("ascii") == delivery["id"]
        assert message.delivery_mode == 2  # Persistent RabbitMQ message.
        received = []

        async def receive(request: httpx.Request) -> httpx.Response:
            received.append(request.headers["X-EventRelay-Id"])
            return httpx.Response(200)

        async with message.process():
            async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
                assert await process_one(harness.db, harness.settings, delivery["id"], client)
        assert received == [event["id"]]
        async with harness.db.sessions() as session:
            current = await session.get(Delivery, delivery["id"])
            outbox = await session.scalar(
                select(Outbox).where(Outbox.delivery_id == delivery["id"])
            )
            assert current.status == "succeeded" and current.attempts == 1
            assert outbox.sent_at is not None
    finally:
        if broker.queue is not None:
            await broker.queue.delete(if_unused=False, if_empty=False)
        await broker.close()
