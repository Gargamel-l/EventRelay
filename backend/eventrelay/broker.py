"""RabbitMQ is a wake-up transport; the database owns delivery state.

Publishing happens before marking an outbox row sent. Publisher confirms and
persistent messages prevent an acknowledged publish from being silently dropped
on a normal broker restart. An uncertain publish is retried and may duplicate;
delivery claims make duplicate wake-ups harmless.
"""

from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import select, update

from .db import Database
from .models import Delivery, Outbox

log = logging.getLogger(__name__)
QUEUE_NAME = "eventrelay.deliveries"


class Broker:
    def __init__(self, url: str, concurrency: int = 8):
        self.url = url
        self.concurrency = concurrency
        self.connection = None
        self.publisher = None
        self.consumer = None
        self.queue = None

    async def open(self) -> Broker:
        import aio_pika

        self.connection = await aio_pika.connect_robust(self.url, timeout=5)
        self.publisher = await self.connection.channel(
            publisher_confirms=True, on_return_raises=True,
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
                content_type="text/plain", message_id=delivery_id,
            ),
            routing_key=QUEUE_NAME, mandatory=True, timeout=5,
        )

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()


async def dispatch_outbox(db: Database, broker: Broker, batch_size: int = 50) -> int:
    """Rows stay unsent on publish/commit errors, including ambiguous confirms."""
    now = time.time()
    count = 0
    async with db.sessions() as session, session.begin():
        query = (
            select(Outbox)
            .join(Delivery, Delivery.id == Outbox.delivery_id)
            .where(
                Outbox.sent_at.is_(None), Outbox.available_at <= now,
                Delivery.status.in_(("pending", "retry")), Delivery.due_at <= now,
            )
            .order_by(Outbox.available_at, Outbox.id)
            .limit(batch_size)
        )
        if db.engine.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True, of=Outbox)
        rows = (await session.scalars(query)).all()
        for row in rows:
            await broker.publish(row.delivery_id)
            await session.execute(
                update(Outbox)
                .where(Outbox.id == row.id, Outbox.sent_at.is_(None))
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
