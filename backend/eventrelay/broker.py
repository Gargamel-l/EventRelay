"""RabbitMQ wake-ups backed by durable delivery state and an outbox.

Publish before marking rows sent; claims make duplicate wake-ups harmless.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from sqlalchemy import select, update

from .db import Database
from .models import Delivery, Outbox

if TYPE_CHECKING:
    from aio_pika.abc import AbstractRobustChannel, AbstractRobustConnection, AbstractRobustQueue

log = logging.getLogger(__name__)
QUEUE_NAME = "eventrelay.deliveries"


class Broker:
    def __init__(self, url: str, concurrency: int = 8) -> None:
        self.url = url
        self.concurrency = concurrency
        self.connection: AbstractRobustConnection | None = None
        self.publisher: AbstractRobustChannel | None = None
        self.consumer: AbstractRobustChannel | None = None
        self.queue: AbstractRobustQueue | None = None

    async def open(self) -> Broker:
        import aio_pika

        self.connection = await aio_pika.connect_robust(self.url, timeout=5)
        self.publisher = await self.connection.channel(
            publisher_confirms=True,
            on_return_raises=True,
        )
        await self.publisher.declare_queue(QUEUE_NAME, durable=True)
        self.consumer = await self.connection.channel()
        await self.consumer.set_qos(prefetch_count=self.concurrency)
        self.queue = await self.consumer.declare_queue(QUEUE_NAME, durable=True)
        return self

    async def publish(self, delivery_id: str) -> None:
        import aio_pika

        await self.publisher.default_exchange.publish(
            aio_pika.Message(
                delivery_id.encode("ascii"),
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                content_type="text/plain",
                message_id=delivery_id,
            ),
            routing_key=QUEUE_NAME,
            mandatory=True,
            timeout=5,
        )

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()


async def dispatch_outbox(db: Database, broker: Broker, batch_size: int = 50) -> int:
    """Rows stay unsent on publish/commit errors, including ambiguous confirms."""
    now = time.time()
    count = 0
    async with db.sessions() as session, session.begin():
        statement = (
            select(Outbox)
            .join(Delivery, Delivery.id == Outbox.delivery_id)
            .where(
                Outbox.sent_at.is_(None),
                Outbox.available_at <= now,
                Delivery.status.in_(("pending", "retry")),
                Delivery.due_at <= now,
            )
            .order_by(Outbox.available_at, Outbox.id)
            .limit(batch_size)
        )
        if db.engine.dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True, of=Outbox)
        outbox_entries = (await session.scalars(statement)).all()
        for entry in outbox_entries:
            await broker.publish(entry.delivery_id)
            await session.execute(
                update(Outbox)
                .where(Outbox.id == entry.id, Outbox.sent_at.is_(None))
                .values(sent_at=time.time())
            )
            count += 1
    return count


async def outbox_loop(db: Database, broker: Broker, stop: asyncio.Event, interval: float) -> None:
    while not stop.is_set():
        try:
            published = await dispatch_outbox(db, broker)
            if published:
                # Drain a backlog without waiting a polling interval per batch.
                await asyncio.sleep(0)
                continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("Outbox publish failed (%s); unsent rows will be retried", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass
