"""One delivery attempt, including transactional claims and fencing.

HTTP cannot provide exactly-once side effects: a receiver may commit a request
whose response is lost. Event IDs remain stable across attempts and replays so
receivers can implement idempotency. All completion writes are fenced by the
claim token, preventing an expired worker from overwriting a newer attempt.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import select, update

from .config import Settings
from .db import Database
from .models import Attempt, Delivery, Endpoint, Event, Outbox, new_id
from .security import sign_payload, validate_target

log = logging.getLogger(__name__)
READY_STATES = ("pending", "retry")
RESPONSE_LIMIT = 2048


@dataclass(frozen=True)
class Claim:
    delivery_id: str
    token: str
    event_id: str
    endpoint_id: str
    endpoint_url: str
    secret: str
    event_type: str
    payload: dict
    event_created_at: float
    number: int
    cycle_attempt: int
    started_at: float


@dataclass(frozen=True)
class Outcome:
    status_code: int | None
    error: str | None
    response_body: str
    duration_ms: float
    retryable: bool
    retry_after: float | None = None

    @property
    def succeeded(self) -> bool:
        return self.status_code is not None and 200 <= self.status_code < 300


async def _reset_outbox(session, delivery_id: str, due_at: float) -> None:
    """The delivery and its scheduling signal must change in one transaction."""
    result = await session.execute(
        update(Outbox)
        .where(Outbox.delivery_id == delivery_id)
        .values(sent_at=None, available_at=due_at)
    )
    if not result.rowcount:
        session.add(Outbox(id=new_id(), delivery_id=delivery_id, available_at=due_at))


async def claim_delivery(db: Database, settings: Settings, delivery_id: str) -> Claim | None:
    now = time.time()
    token = new_id()
    async with db.sessions() as session, session.begin():
        statement = (
            select(Delivery, Endpoint, Event)
            .join(Endpoint, Endpoint.id == Delivery.endpoint_id)
            .join(Event, Event.id == Delivery.event_id)
            .where(
                Delivery.id == delivery_id,
                Delivery.status.in_(READY_STATES),
                Delivery.due_at <= now,
            )
        )
        if db.engine.dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True, of=Delivery)
        row = (await session.execute(statement)).first()
        if row is None:
            return None
        delivery, endpoint, event = row
        original_status = delivery.status
        # The CAS is also required for SQLite, whose SELECT FOR UPDATE is a no-op.
        reserved = await session.execute(
            update(Delivery)
            .where(
                Delivery.id == delivery_id,
                Delivery.status.in_(READY_STATES),
                Delivery.due_at <= now,
            )
            .values(
                status="in_flight",
                claim_token=token,
                lease_until=now + max(settings.lease_seconds, settings.request_timeout * 2 + 5),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if not reserved.rowcount:
            return None
        if not endpoint.enabled:
            await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id, Delivery.claim_token == token)
                .values(
                    status="dead", last_error="Endpoint is disabled", last_status_code=None, claim_token=None,
                    lease_until=None, updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            return None
        # Serialise scheduling decisions per endpoint in PostgreSQL. At most
        # one outstanding HTTP request per endpoint keeps a hanging receiver
        # from consuming every available worker slot. SQLite serialises writers.
        if db.engine.dialect.name == "postgresql":
            await session.execute(
                select(Endpoint.id).where(Endpoint.id == endpoint.id).with_for_update()
            )
        active = await session.scalar(
            select(Delivery.lease_until)
            .where(
                Delivery.endpoint_id == endpoint.id, Delivery.id != delivery_id,
                Delivery.status == "in_flight", Delivery.lease_until > now,
            )
            .limit(1)
        )
        interval = 1.0 / max(1, endpoint.rate_limit_per_second)
        if active is not None:
            due_at = min(active, now + settings.poll_interval)
            await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id, Delivery.claim_token == token)
                .values(
                    status=original_status, claim_token=None, lease_until=None,
                    due_at=due_at, updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            await _reset_outbox(session, delivery_id, due_at)
            return None
        slot = await session.execute(
            update(Endpoint)
            .where(Endpoint.id == endpoint.id, Endpoint.next_slot_at <= now)
            .values(next_slot_at=now + interval)
            .execution_options(synchronize_session=False)
        )
        if not slot.rowcount:
            # Do not consume retry budget while waiting for an endpoint's slot.
            next_slot = await session.scalar(
                select(Endpoint.next_slot_at).where(Endpoint.id == endpoint.id)
            )
            due_at = max(now + 0.02, next_slot or now + interval)
            await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id, Delivery.claim_token == token)
                .values(
                    status=original_status, claim_token=None, lease_until=None,
                    due_at=due_at, updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            await _reset_outbox(session, delivery_id, due_at)
            return None
        number = delivery.attempts + 1
        cycle_attempt = delivery.cycle_attempts + 1
        await session.execute(
            update(Delivery)
            .where(Delivery.id == delivery_id, Delivery.claim_token == token)
            .values(attempts=number, cycle_attempts=cycle_attempt)
            .execution_options(synchronize_session=False)
        )
        return Claim(
            delivery_id=delivery_id, token=token, event_id=event.id,
            endpoint_id=endpoint.id, endpoint_url=endpoint.url, secret=endpoint.secret,
            event_type=event.event_type, payload=event.payload,
            event_created_at=event.created_at, number=number,
            cycle_attempt=cycle_attempt, started_at=now,
        )


def encode_event(claim: Claim) -> bytes:
    created = datetime.fromtimestamp(claim.event_created_at, UTC).isoformat()
    return json.dumps(
        {"id": claim.event_id, "event_type": claim.event_type,
         "created_at": created, "payload": claim.payload},
        separators=(",", ":"), ensure_ascii=False, sort_keys=True,
    ).encode("utf-8")


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    if not value:
        return None
    now = time.time() if now is None else now
    try:
        return max(0.0, float(int(value)))
    except (ValueError, OverflowError):
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return max(0.0, parsed.timestamp() - now)
        except (ValueError, OverflowError, TypeError):
            return None


def retry_delay(settings: Settings, attempt: int, retry_after: float | None = None) -> float:
    # Bounded jitter prevents synchronized retries from overwhelming a receiver.
    base = settings.retry_base_seconds * (2 ** min(max(attempt - 1, 0), 30))
    delay = min(settings.max_retry_seconds, base * random.uniform(0.75, 1.25))
    if retry_after is not None:
        delay = max(delay, min(settings.max_retry_seconds, retry_after))
    return max(0.01, delay)


async def request_delivery(claim: Claim, settings: Settings, client: httpx.AsyncClient) -> Outcome:
    started = time.monotonic()
    status: int | None = None
    response_text = ""
    retry_after: float | None = None
    try:
        # Registration-time checks are insufficient: DNS answers can change.
        # Untrusted deployments also require an egress proxy/firewall; this is
        # revalidation, not DNS pinning across httpx's independent resolution.
        async with asyncio.timeout(settings.request_timeout):
            await validate_target(claim.endpoint_url, settings.allow_private_urls)
        body = encode_event(claim)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "EventRelay/0.1",
            "X-EventRelay-Id": claim.event_id,
            "X-EventRelay-Timestamp": timestamp,
            "X-EventRelay-Signature": sign_payload(claim.secret, timestamp, body),
            "X-EventRelay-Delivery": claim.delivery_id,
            "X-EventRelay-Endpoint": claim.endpoint_id,
            "X-EventRelay-Attempt": str(claim.number),
        }
        async with asyncio.timeout(settings.request_timeout):
            async with client.stream(
                "POST", claim.endpoint_url, content=body, headers=headers,
                follow_redirects=False, timeout=settings.request_timeout,
            ) as response:
                status = response.status_code
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                chunks = bytearray()
                if response.is_stream_consumed:
                    # In-process transports may return an already-read body.
                    chunks.extend(response.content[:RESPONSE_LIMIT])
                else:
                    async for chunk in response.aiter_raw():
                        chunks.extend(chunk[: RESPONSE_LIMIT - len(chunks)])
                        if len(chunks) >= RESPONSE_LIMIT:
                            break
                response_text = bytes(chunks).decode("utf-8", errors="replace")
        ok = 200 <= status < 300
        retryable = status >= 500 or status in (408, 409, 425, 429)
        return Outcome(
            status, None if ok else f"Receiver returned HTTP {status}", response_text,
            (time.monotonic() - started) * 1000, retryable, retry_after,
        )
    except ValueError as exc:
        transient_dns = isinstance(exc.__cause__, (OSError, TimeoutError))
        return Outcome(None, f"Target rejected: {exc}", "",
                       (time.monotonic() - started) * 1000, transient_dns)
    except (TimeoutError, httpx.TimeoutException):
        return Outcome(None, "Request timed out; receiver outcome is unknown", "",
                       (time.monotonic() - started) * 1000, True)
    except httpx.HTTPError as exc:
        # Do not persist exception URLs, bodies or credentials in diagnostics.
        return Outcome(None, f"Network error: {type(exc).__name__}", "",
                       (time.monotonic() - started) * 1000, True)
    except OSError as exc:
        return Outcome(None, f"Network error: {type(exc).__name__}", "",
                       (time.monotonic() - started) * 1000, True)


async def finish_delivery(db: Database, settings: Settings, claim: Claim, outcome: Outcome) -> bool:
    now = time.time()
    if outcome.succeeded:
        status = "succeeded"
    elif outcome.retryable and claim.cycle_attempt < settings.max_attempts:
        status = "retry"
    else:
        status = "dead"
    due_at = now + retry_delay(settings, claim.cycle_attempt, outcome.retry_after) if status == "retry" else now
    async with db.sessions() as session, session.begin():
        updated = await session.execute(
            update(Delivery)
            .where(
                Delivery.id == claim.delivery_id,
                Delivery.status == "in_flight",
                Delivery.claim_token == claim.token,
            )
            .values(
                status=status, due_at=due_at, claim_token=None, lease_until=None,
                last_status_code=outcome.status_code, last_error=outcome.error, updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if not updated.rowcount:
            log.warning("Ignored expired completion delivery=%s attempt=%s", claim.delivery_id, claim.number)
            return False
        session.add(Attempt(
            id=new_id(), delivery_id=claim.delivery_id, number=claim.number,
            status_code=outcome.status_code, error=outcome.error,
            duration_ms=outcome.duration_ms, response_body=outcome.response_body,
            started_at=claim.started_at, completed_at=now,
        ))
        if status == "retry":
            await _reset_outbox(session, claim.delivery_id, due_at)
    log.info("delivery=%s attempt=%s status=%s http=%s duration_ms=%.1f",
             claim.delivery_id, claim.number, status, outcome.status_code, outcome.duration_ms)
    return True


async def recover_expired_leases(db: Database, settings: Settings) -> int:
    """Recover interrupted work; its remote outcome is deliberately unknown."""
    now = time.time()
    recovered = 0
    async with db.sessions() as session, session.begin():
        query = select(Delivery).where(
            Delivery.status == "in_flight", Delivery.lease_until <= now,
        ).limit(100)
        if db.engine.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        rows = (await session.scalars(query)).all()
        for delivery in rows:
            token = delivery.claim_token
            terminal = delivery.cycle_attempts >= settings.max_attempts
            result = await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery.id, Delivery.status == "in_flight",
                       Delivery.claim_token == token, Delivery.lease_until <= now)
                .values(status="dead" if terminal else "retry", claim_token=None,
                        lease_until=None, due_at=now, updated_at=now,
                        last_status_code=None,
                        last_error="Worker lease expired; receiver outcome is unknown")
                .execution_options(synchronize_session=False)
            )
            if not result.rowcount:
                continue
            exists = await session.scalar(select(Attempt.id).where(
                Attempt.delivery_id == delivery.id, Attempt.number == delivery.attempts,
            ))
            if not exists and delivery.attempts:
                session.add(Attempt(
                    id=new_id(), delivery_id=delivery.id, number=delivery.attempts,
                    status_code=None, error="Worker interrupted; receiver outcome is unknown",
                    duration_ms=max(0.0, (now - delivery.updated_at) * 1000),
                    response_body="", started_at=delivery.updated_at, completed_at=now,
                ))
            if not terminal:
                await _reset_outbox(session, delivery.id, now)
            recovered += 1
    if recovered:
        log.warning("Recovered %s expired worker leases", recovered)
    return recovered


async def process_one(
    db: Database, settings: Settings, delivery_id: str, client: httpx.AsyncClient | None = None,
) -> bool:
    """Claim and try one due delivery. False means no send or a stale completion."""
    claim = await claim_delivery(db, settings, delivery_id)
    if claim is None:
        return False
    if client is not None:
        outcome = await request_delivery(claim, settings, client)
    else:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as owned_client:
            outcome = await request_delivery(claim, settings, owned_client)
    return await finish_delivery(db, settings, claim, outcome)
