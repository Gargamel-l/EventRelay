"""Run with ``python -m eventrelay.worker`` or embed for the local demo.

The SQLite/database transport runs the same claim, retry and fencing code as
RabbitMQ. It is intended for local demos. PostgreSQL + RabbitMQ is the deployment
path for multiple concurrent worker processes.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from typing import TYPE_CHECKING

import httpx
from sqlalchemy import select

from .broker import Broker, outbox_loop
from .config import Settings
from .db import Database
from .delivery import process_one, recover_expired_leases
from .models import Delivery

if TYPE_CHECKING:
    from aio_pika.abc import AbstractIncomingMessage

__all__ = ["process_one", "recover_expired_leases", "run_worker"]
log = logging.getLogger(__name__)


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def _database_loop(
    db: Database,
    settings: Settings,
    stop: asyncio.Event,
    client: httpx.AsyncClient,
) -> None:
    while not stop.is_set():
        try:
            await recover_expired_leases(db, settings)
            async with db.sessions() as session:
                delivery_ids = list(
                    await session.scalars(
                        select(Delivery.id)
                        .where(
                            Delivery.status.in_(("pending", "retry")),
                            Delivery.due_at <= time.time(),
                        )
                        .order_by(Delivery.due_at, Delivery.created_at)
                        .limit(settings.worker_concurrency)
                    )
                )
            if delivery_ids:
                results = await asyncio.gather(
                    *(
                        process_one(db, settings, delivery_id, client)
                        for delivery_id in delivery_ids
                    ),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, BaseException):
                        log.error(
                            "Delivery task failed; lease recovery will retry: %s",
                            type(result).__name__,
                        )
                # A short delay avoids spinning if every due item is contended.
                await _pause(stop, min(0.05, settings.poll_interval))
                continue
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Database polling failed; retrying")
        await _pause(stop, settings.poll_interval)


async def _rabbit_loop(
    db: Database,
    settings: Settings,
    stop: asyncio.Event,
    client: httpx.AsyncClient,
) -> None:
    while not stop.is_set():
        broker = Broker(settings.rabbitmq_url, settings.worker_concurrency)
        consumer_tasks: set[asyncio.Task[None]] = set()
        dispatcher: asyncio.Task[None] | None = None
        consumer_tag: str | None = None
        try:
            await broker.open()
            dispatcher = asyncio.create_task(
                outbox_loop(db, broker, stop, settings.poll_interval),
                name="outbox-dispatcher",
            )

            async def handle(
                message: AbstractIncomingMessage,
                in_flight: set[asyncio.Task[None]] = consumer_tasks,
            ) -> None:
                task = asyncio.current_task()
                if task is not None:
                    in_flight.add(task)
                try:
                    # Acknowledge only after the durable state transition so a
                    # process crash redelivers the wake-up.
                    async with message.process(requeue=True, ignore_processed=True):
                        try:
                            delivery_id = message.body.decode("ascii")
                        except UnicodeDecodeError:
                            await message.reject(requeue=False)
                            return
                        if len(delivery_id) > 64:
                            await message.reject(requeue=False)
                            return
                        await process_one(db, settings, delivery_id, client)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.error(
                        "Consumer task failed (%s); message will be requeued", type(exc).__name__
                    )
                    await _pause(stop, min(1.0, settings.poll_interval))
                finally:
                    if task is not None:
                        in_flight.discard(task)

            consumer_tag = await broker.queue.consume(handle)
            log.info("RabbitMQ worker ready concurrency=%s", settings.worker_concurrency)
            while not stop.is_set():
                await recover_expired_leases(db, settings)
                await _pause(stop, settings.poll_interval)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Broker exception messages can contain URLs with credentials.
            log.error("Worker connection failed (%s); reconnecting", type(exc).__name__)
            await _pause(stop, max(1.0, settings.poll_interval))
        finally:
            if consumer_tag is not None and broker.queue is not None:
                try:
                    await broker.queue.cancel(consumer_tag)
                except Exception:
                    log.debug("Consumer already disconnected", exc_info=True)
            if dispatcher is not None:
                dispatcher.cancel()
                await asyncio.gather(dispatcher, return_exceptions=True)
            if consumer_tasks:
                _, pending = await asyncio.wait(
                    consumer_tasks,
                    timeout=settings.request_timeout * 2 + 5,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            await broker.close()


async def run_worker(db: Database, settings: Settings, stop: asyncio.Event) -> None:
    limits = httpx.Limits(
        max_connections=settings.worker_concurrency,
        max_keepalive_connections=settings.worker_concurrency,
    )
    async with httpx.AsyncClient(
        timeout=settings.request_timeout,
        follow_redirects=False,
        trust_env=False,
        limits=limits,
    ) as client:
        log.info(
            "Starting worker transport=%s", "rabbitmq" if settings.rabbitmq_url else "database"
        )
        if settings.rabbitmq_url:
            await _rabbit_loop(db, settings, stop, client)
        else:
            await _database_loop(db, settings, stop, client)


async def _main() -> None:
    settings = Settings()
    db = Database(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except (NotImplementedError, RuntimeError):
            # Windows' default asyncio loop has no add_signal_handler support.
            pass
    try:
        await db.create_schema()
        await run_worker(db, settings, stop)
    finally:
        await db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
