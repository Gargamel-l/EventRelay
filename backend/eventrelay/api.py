"""HTTP API, transactional event acceptance and operational demo controls."""

import asyncio
import hashlib
import hmac
import json
import math
import secrets
import time
from collections import defaultdict
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import Row, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Attempt, Delivery, DemoState, Endpoint, Event, Outbox, Project, new_id, utcnow
from .schemas import (
    DemoBurst,
    EndpointCreate,
    EndpointPatch,
    EventCreate,
    ProjectCreate,
    ReceiverMode,
)
from .security import hash_api_key, make_api_key, sign_payload, validate_target
from .serialization import attempt_dict, delivery_dict, endpoint_dict, event_dict, iso

router = APIRouter()
DEMO_EVENT_TYPES = ("order.created", "payment.completed", "report.ready")


def _admin_ok(request: Request, token: str | None) -> bool:
    expected_token = request.app.state.settings.admin_token
    return bool(
        expected_token and token and hmac.compare_digest(token.encode(), expected_token.encode())
    )


async def require_admin(
    request: Request, x_admin_token: Annotated[str | None, Header()] = None
) -> None:
    if not _admin_ok(request, x_admin_token):
        raise HTTPException(401, "A valid X-Admin-Token is required")


protected = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])
public = APIRouter()


def _transport(request: Request) -> str:
    return "rabbitmq" if request.app.state.settings.rabbitmq_url else "database"


def _demo(request: Request) -> None:
    if not request.app.state.settings.demo_mode:
        raise HTTPException(404, "Demo mode is disabled")


async def _project(session: AsyncSession, project_id: str) -> Project:
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


def _project_dict(project: Project, endpoints: int = 0, events: int = 0) -> dict[str, Any]:
    return {
        "id": project.id,
        "name": project.name,
        "created_at": iso(project.created_at),
        "endpoint_count": endpoints,
        "event_count": events,
    }


def _fingerprint(event_type: str, payload: dict[str, Any]) -> str:
    try:
        body = json.dumps(
            {"event_type": event_type, "payload": payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    except (ValueError, TypeError):
        raise HTTPException(422, "Payload must be JSON without NaN or Infinity") from None
    if len(body) > 256 * 1024:
        raise HTTPException(413, "Event payload exceeds 256 KiB")
    return hashlib.sha256(body).hexdigest()


async def _accept_event(session: AsyncSession, data: EventCreate) -> tuple[Event, int, bool]:
    """The caller owns the transaction: event, fanout and outbox commit together."""
    fingerprint = _fingerprint(data.event_type, data.payload)
    if data.idempotency_key is not None:
        existing_event = await session.scalar(
            select(Event).where(
                Event.project_id == data.project_id,
                Event.idempotency_key == data.idempotency_key,
            )
        )
        if existing_event is not None:
            if not hmac.compare_digest(existing_event.payload_hash, fingerprint):
                raise HTTPException(
                    409, "Idempotency key was already used with different event data"
                )
            delivery_count = await session.scalar(
                select(func.count())
                .select_from(Delivery)
                .where(Delivery.event_id == existing_event.id)
            )
            return existing_event, int(delivery_count or 0), True
    now = utcnow()
    event = Event(
        id=new_id(),
        project_id=data.project_id,
        event_type=data.event_type,
        payload=data.payload,
        payload_hash=fingerprint,
        idempotency_key=data.idempotency_key,
        created_at=now,
    )
    session.add(event)
    await session.flush()
    endpoints = (
        await session.scalars(
            select(Endpoint).where(
                Endpoint.project_id == data.project_id, Endpoint.enabled.is_(True)
            )
        )
    ).all()
    queued_deliveries: list[Delivery] = []
    for endpoint in endpoints:
        if "*" not in endpoint.event_types and data.event_type not in endpoint.event_types:
            continue
        delivery = Delivery(
            id=new_id(),
            project_id=data.project_id,
            event_id=event.id,
            endpoint_id=endpoint.id,
            status="pending",
            attempts=0,
            cycle_attempts=0,
            replay_count=0,
            due_at=now,
            created_at=now,
            updated_at=now,
        )
        queued_deliveries.append(delivery)
    session.add_all(queued_deliveries)
    await session.flush()
    session.add_all(
        [
            Outbox(id=new_id(), delivery_id=delivery.id, available_at=now)
            for delivery in queued_deliveries
        ]
    )
    return event, len(queued_deliveries), False


def _joined_delivery(delivery: Delivery, event: Event, endpoint: Endpoint) -> dict[str, Any]:
    return {
        **delivery_dict(delivery),
        "event_type": event.event_type,
        "endpoint_name": endpoint.name,
        "endpoint_url": endpoint.url,
    }


async def _delivery_rows(
    session: AsyncSession,
    project_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> Sequence[Row[tuple[Delivery, Event, Endpoint]]]:
    statement = (
        select(Delivery, Event, Endpoint)
        .join(Event, Delivery.event_id == Event.id)
        .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
    )
    if project_id:
        statement = statement.where(Delivery.project_id == project_id)
    if status:
        statement = statement.where(Delivery.status == status)
    statement = statement.order_by(Delivery.created_at.desc(), Delivery.id).limit(limit)
    return (await session.execute(statement)).all()


@public.get("/health/live", tags=["Health"])
async def live() -> dict:
    return {"status": "ok"}


@public.get("/health/ready", tags=["Health"])
async def ready(request: Request) -> dict:
    try:
        async with request.app.state.db.sessions() as session:
            await session.execute(text("SELECT 1"))
        if request.app.state.settings.rabbitmq_url:
            import aio_pika

            connection = await aio_pika.connect(request.app.state.settings.rabbitmq_url, timeout=3)
            await connection.close()
    except Exception:
        raise HTTPException(503, "A required dependency is unavailable") from None
    return {"status": "ok", "transport": _transport(request)}


@protected.get("/session", tags=["Session"])
async def session_info(request: Request) -> dict:
    return {
        "name": "EventRelay",
        "demo_mode": request.app.state.settings.demo_mode,
        "transport": _transport(request),
    }


@protected.get("/projects", tags=["Projects"])
async def projects(request: Request) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        project_rows = (await session.scalars(select(Project).order_by(Project.created_at))).all()
        endpoint_counts = dict(
            (
                await session.execute(
                    select(Endpoint.project_id, func.count()).group_by(Endpoint.project_id)
                )
            ).all()
        )
        event_counts = dict(
            (
                await session.execute(
                    select(Event.project_id, func.count()).group_by(Event.project_id)
                )
            ).all()
        )
        return [
            _project_dict(
                project, endpoint_counts.get(project.id, 0), event_counts.get(project.id, 0)
            )
            for project in project_rows
        ]


@protected.post("/projects", status_code=201, tags=["Projects"])
async def create_project(data: ProjectCreate, request: Request) -> dict:
    api_key = make_api_key()
    project = Project(
        id=new_id(), name=data.name, api_key_hash=hash_api_key(api_key), created_at=utcnow()
    )
    async with request.app.state.db.sessions() as session, session.begin():
        session.add(project)
    return {**_project_dict(project), "api_key": api_key}


@protected.get("/endpoints", tags=["Endpoints"])
async def endpoints(request: Request, project_id: str | None = None) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        statement = select(Endpoint).order_by(Endpoint.created_at)
        if project_id:
            await _project(session, project_id)
            statement = statement.where(Endpoint.project_id == project_id)
        return [endpoint_dict(endpoint) for endpoint in (await session.scalars(statement)).all()]


@protected.post("/endpoints", status_code=201, tags=["Endpoints"])
async def create_endpoint(data: EndpointCreate, request: Request) -> dict:
    try:
        await validate_target(data.url, request.app.state.settings.allow_private_urls)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    endpoint = Endpoint(
        id=new_id(),
        project_id=data.project_id,
        name=data.name,
        url=data.url,
        secret=secrets.token_urlsafe(32),
        event_types=data.event_types,
        enabled=True,
        rate_limit_per_second=data.rate_limit_per_second,
        next_slot_at=0,
        created_at=utcnow(),
    )
    async with request.app.state.db.sessions() as session, session.begin():
        await _project(session, data.project_id)
        session.add(endpoint)
    return {**endpoint_dict(endpoint), "secret": endpoint.secret}


@protected.patch("/endpoints/{endpoint_id}", tags=["Endpoints"])
async def patch_endpoint(endpoint_id: str, data: EndpointPatch, request: Request) -> dict:
    async with request.app.state.db.sessions() as session, session.begin():
        endpoint = await session.get(Endpoint, endpoint_id)
        if endpoint is None:
            raise HTTPException(404, "Endpoint not found")
        for field, value in data.model_dump(exclude_none=True).items():
            setattr(endpoint, field, value)
    return endpoint_dict(endpoint)


@protected.get("/events", tags=["Events"])
async def events(
    request: Request, project_id: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        statement = select(Event).order_by(Event.created_at.desc(), Event.id).limit(limit)
        if project_id:
            await _project(session, project_id)
            statement = statement.where(Event.project_id == project_id)
        event_rows = (await session.scalars(statement)).all()
        delivery_counts = {}
        if event_rows:
            delivery_counts = dict(
                (
                    await session.execute(
                        select(Delivery.event_id, func.count())
                        .where(Delivery.event_id.in_([event.id for event in event_rows]))
                        .group_by(Delivery.event_id)
                    )
                ).all()
            )
        return [
            {**event_dict(event), "delivery_count": delivery_counts.get(event.id, 0)}
            for event in event_rows
        ]


@public.post("/api/v1/events", tags=["Events"])
async def publish_event(
    data: EventCreate,
    request: Request,
    response: Response,
    x_admin_token: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> dict:
    if idempotency_key is not None:
        if data.idempotency_key and data.idempotency_key != idempotency_key:
            raise HTTPException(422, "Header and body idempotency keys do not match")
        if not idempotency_key.strip():
            raise HTTPException(422, "Idempotency key must not be empty")
        data = data.model_copy(update={"idempotency_key": idempotency_key})
    session_factory = request.app.state.db.sessions
    async with session_factory() as session:
        project = await session.get(Project, data.project_id)
        is_admin = _admin_ok(request, x_admin_token)
        has_project_key = bool(
            project
            and x_api_key
            and hmac.compare_digest(hash_api_key(x_api_key), project.api_key_hash)
        )
        if not is_admin and not has_project_key:
            raise HTTPException(401, "A valid project X-API-Key or X-Admin-Token is required")
        if project is None:
            raise HTTPException(404, "Project not found")
        try:
            event, delivery_count, duplicate = await _accept_event(session, data)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            if data.idempotency_key is None:
                raise
            existing_event = await session.scalar(
                select(Event).where(
                    Event.project_id == data.project_id,
                    Event.idempotency_key == data.idempotency_key,
                )
            )
            if existing_event is None:
                raise
            if existing_event.payload_hash != _fingerprint(data.event_type, data.payload):
                raise HTTPException(
                    409, "Idempotency key was already used with different event data"
                ) from None
            event = existing_event
            delivery_count = int(
                await session.scalar(
                    select(func.count()).select_from(Delivery).where(Delivery.event_id == event.id)
                )
                or 0
            )
            duplicate = True
        response.status_code = 200 if duplicate else 202
        return {"event": event_dict(event), "deliveries": delivery_count, "duplicate": duplicate}


@protected.get("/deliveries", tags=["Deliveries"])
async def deliveries(
    request: Request,
    project_id: str | None = None,
    status: Annotated[
        str | None, Query(pattern=r"^(pending|in_flight|retry|succeeded|dead)$")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        if project_id:
            await _project(session, project_id)
        rows = await _delivery_rows(session, project_id, status, limit)
        return [_joined_delivery(*row) for row in rows]


@protected.get("/deliveries/{delivery_id}", tags=["Deliveries"])
async def delivery_detail(delivery_id: str, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        row = (
            await session.execute(
                select(Delivery, Event, Endpoint)
                .join(Event, Delivery.event_id == Event.id)
                .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
                .where(Delivery.id == delivery_id)
            )
        ).first()
        if row is None:
            raise HTTPException(404, "Delivery not found")
        attempts = (
            await session.scalars(
                select(Attempt)
                .where(Attempt.delivery_id == delivery_id)
                .order_by(Attempt.number, Attempt.started_at)
            )
        ).all()
        delivery, event, endpoint = row
        return {
            "delivery": _joined_delivery(delivery, event, endpoint),
            "event": event_dict(event),
            "attempts": [attempt_dict(attempt) for attempt in attempts],
        }


@protected.post("/deliveries/{delivery_id}/replay", tags=["Deliveries"])
async def replay(delivery_id: str, request: Request) -> dict:
    async with request.app.state.db.sessions() as session, session.begin():
        now = utcnow()
        result = await session.execute(
            update(Delivery)
            .where(Delivery.id == delivery_id, Delivery.status.in_(["dead", "succeeded"]))
            .values(
                status="pending",
                replay_count=Delivery.replay_count + 1,
                cycle_attempts=0,
                due_at=now,
                updated_at=now,
                lease_until=None,
                claim_token=None,
                last_error=None,
                last_status_code=None,
            )
        )
        if not result.rowcount:
            if await session.get(Delivery, delivery_id) is None:
                raise HTTPException(404, "Delivery not found")
            raise HTTPException(409, "Only succeeded or dead deliveries can be replayed")
        outbox = await session.scalar(select(Outbox).where(Outbox.delivery_id == delivery_id))
        if outbox:
            outbox.available_at = now
            outbox.sent_at = None
        else:
            session.add(Outbox(id=new_id(), delivery_id=delivery_id, available_at=now))
        delivery = await session.get(Delivery, delivery_id, populate_existing=True)
        event = await session.get(Event, delivery.event_id)
        endpoint = await session.get(Endpoint, delivery.endpoint_id)
        return _joined_delivery(delivery, event, endpoint)


@protected.get("/overview", tags=["Observability"])
async def overview(request: Request, project_id: str | None = None) -> dict:
    async with request.app.state.db.sessions() as session:
        if project_id:
            await _project(session, project_id)
        counts_statement = select(Delivery.status, func.count()).group_by(Delivery.status)
        events_statement = select(func.count()).select_from(Event)
        latency_statement = select(func.avg(Attempt.duration_ms)).join(
            Delivery, Attempt.delivery_id == Delivery.id
        )
        if project_id:
            counts_statement = counts_statement.where(Delivery.project_id == project_id)
            events_statement = events_statement.where(Event.project_id == project_id)
            latency_statement = latency_statement.where(Delivery.project_id == project_id)
        counts = dict((await session.execute(counts_statement)).all())
        totals = {
            key: counts.get(key, 0)
            for key in ["succeeded", "pending", "retry", "in_flight", "dead"]
        }
        totals["deliveries"] = sum(totals.values())
        totals["events"] = int(await session.scalar(events_statement) or 0)
        terminal_count = totals["succeeded"] + totals["dead"]
        current_hour = int(utcnow() // 3600) * 3600
        start_hour = current_hour - 23 * 3600
        # Bucket in Python for SQLite/PostgreSQL parity; only the last 24 hours are loaded.
        activity_statement = select(Delivery.status, Delivery.created_at).where(
            Delivery.created_at >= start_hour
        )
        if project_id:
            activity_statement = activity_statement.where(Delivery.project_id == project_id)
        buckets = defaultdict(lambda: {"succeeded": 0, "failed": 0, "pending": 0})
        for status, created_at in (await session.execute(activity_statement)).all():
            bucket = int(created_at // 3600) * 3600
            if status == "succeeded":
                category = "succeeded"
            elif status == "dead":
                category = "failed"
            else:
                category = "pending"
            buckets[bucket][category] += 1
        activity = [
            {"bucket": iso(start_hour + offset * 3600), **buckets[start_hour + offset * 3600]}
            for offset in range(24)
        ]
        recent_deliveries = [
            _joined_delivery(*row) for row in await _delivery_rows(session, project_id, limit=8)
        ]
        return {
            "totals": totals,
            "success_rate": round(100 * totals["succeeded"] / terminal_count, 2)
            if terminal_count
            else 0,
            "avg_latency_ms": round(float(await session.scalar(latency_statement) or 0), 2),
            "activity": activity,
            "recent_deliveries": recent_deliveries,
            "transport": _transport(request),
        }


@public.get("/metrics", dependencies=[Depends(require_admin)], tags=["Observability"])
async def metrics(request: Request) -> PlainTextResponse:
    async with request.app.state.db.sessions() as session:
        counts = dict(
            (
                await session.execute(
                    select(Delivery.status, func.count()).group_by(Delivery.status)
                )
            ).all()
        )
        attempt_count = int(await session.scalar(select(func.count()).select_from(Attempt)) or 0)
        average_duration_ms = float(
            await session.scalar(select(func.avg(Attempt.duration_ms))) or 0
        )
        oldest_due_at = await session.scalar(
            select(func.min(Delivery.due_at)).where(Delivery.status.in_(["pending", "retry"]))
        )
        lines = [
            "# HELP eventrelay_deliveries Current deliveries by state.",
            "# TYPE eventrelay_deliveries gauge",
        ]
        for state in ["pending", "in_flight", "retry", "succeeded", "dead"]:
            lines.append(f'eventrelay_deliveries{{status="{state}"}} {counts.get(state, 0)}')
        lines += [
            "# HELP eventrelay_recorded_attempts Persisted completed HTTP attempts.",
            "# TYPE eventrelay_recorded_attempts gauge",
            f"eventrelay_recorded_attempts {attempt_count}",
            "# HELP eventrelay_attempt_duration_ms Average persisted attempt duration.",
            "# TYPE eventrelay_attempt_duration_ms gauge",
            f"eventrelay_attempt_duration_ms {average_duration_ms:.3f}",
            "# HELP eventrelay_oldest_due_age_seconds Age of the oldest due queued delivery.",
            "# TYPE eventrelay_oldest_due_age_seconds gauge",
            f"eventrelay_oldest_due_age_seconds {max(0, utcnow() - oldest_due_at) if oldest_due_at else 0:.3f}",
        ]
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@protected.post("/demo/seed", tags=["Demo"])
async def seed_demo(request: Request) -> dict:
    _demo(request)
    settings = request.app.state.settings
    try:
        await validate_target(settings.demo_receiver_url, settings.allow_private_urls)
    except ValueError as exc:
        raise HTTPException(422, f"Demo receiver URL is not allowed: {exc}") from None
    async with request.app.state.db.sessions() as session, session.begin():
        project = await session.scalar(
            select(Project)
            .where(Project.name == "EventRelay Demo")
            .order_by(Project.created_at)
            .limit(1)
        )
        if project:
            endpoint = await session.scalar(
                select(Endpoint)
                .where(
                    Endpoint.project_id == project.id, Endpoint.url == settings.demo_receiver_url
                )
                .limit(1)
            )
        else:
            project = Project(
                id=new_id(),
                name="EventRelay Demo",
                api_key_hash=hash_api_key(make_api_key()),
                created_at=utcnow(),
            )
            session.add(project)
            await session.flush()
            endpoint = None
        created_endpoint = endpoint is None
        if created_endpoint:
            endpoint = Endpoint(
                id=new_id(),
                project_id=project.id,
                name="Demo receiver",
                url=settings.demo_receiver_url,
                secret=secrets.token_urlsafe(32),
                event_types=["*"],
                enabled=True,
                rate_limit_per_second=5,
                next_slot_at=0,
                created_at=utcnow(),
            )
            session.add(endpoint)
            await session.flush()
        if await session.get(DemoState, "receiver") is None:
            session.add(DemoState(id="receiver", mode="healthy"))
        if created_endpoint:
            for index in range(6):
                await _accept_event(
                    session,
                    EventCreate(
                        project_id=project.id,
                        event_type=DEMO_EVENT_TYPES[index % len(DEMO_EVENT_TYPES)],
                        payload={
                            "reference": f"DEMO-{index + 1:04d}",
                            "source": "EventRelay demo",
                            "sequence": index + 1,
                        },
                    ),
                )
        return {
            "project_id": project.id,
            "endpoint_id": endpoint.id,
            "message": "Demo ready. Events are delivered by the real worker.",
        }


@protected.post("/demo/burst", tags=["Demo"])
async def burst(data: DemoBurst, request: Request) -> dict:
    _demo(request)
    async with request.app.state.db.sessions() as session, session.begin():
        await _project(session, data.project_id)
        for index in range(data.count):
            await _accept_event(
                session,
                EventCreate(
                    project_id=data.project_id,
                    event_type=DEMO_EVENT_TYPES[index % len(DEMO_EVENT_TYPES)],
                    payload={
                        "reference": f"EVT-{secrets.token_hex(4).upper()}",
                        "source": "demo burst",
                        "sequence": index + 1,
                    },
                ),
            )
    return {"created": data.count}


@protected.get("/demo/receiver", tags=["Demo"])
async def receiver_status(request: Request) -> dict:
    _demo(request)
    async with request.app.state.db.sessions() as session:
        state = await session.get(DemoState, "receiver")
        return {"mode": state.mode if state else "healthy"}


@protected.post("/demo/receiver", tags=["Demo"])
async def receiver_mode(data: ReceiverMode, request: Request) -> dict:
    _demo(request)
    async with request.app.state.db.sessions() as session, session.begin():
        state = await session.get(DemoState, "receiver")
        if state:
            state.mode = data.mode
        else:
            session.add(DemoState(id="receiver", mode=data.mode))
    return {"mode": data.mode}


@public.post("/demo/receiver", tags=["Demo"])
async def demo_receiver(request: Request) -> JSONResponse:
    _demo(request)
    body = await request.body()
    if len(body) > 300 * 1024:
        raise HTTPException(413, "Request exceeds 300 KiB")
    event_id = request.headers.get("X-EventRelay-Id", "")
    endpoint_id = request.headers.get("X-EventRelay-Endpoint", "")
    timestamp = request.headers.get("X-EventRelay-Timestamp", "")
    signature = request.headers.get("X-EventRelay-Signature", "")
    try:
        timestamp_seconds = float(timestamp)
        if not math.isfinite(timestamp_seconds) or abs(time.time() - timestamp_seconds) > 300:
            raise ValueError
    except ValueError:
        raise HTTPException(401, "Invalid webhook timestamp") from None
    async with request.app.state.db.sessions() as session:
        endpoints = (
            await session.scalars(
                select(Endpoint)
                .join(Delivery, Delivery.endpoint_id == Endpoint.id)
                .where(
                    Delivery.event_id == event_id,
                    Endpoint.id == endpoint_id,
                    Endpoint.url == request.app.state.settings.demo_receiver_url,
                )
            )
        ).all()
        signature_valid = any(
            hmac.compare_digest(
                sign_payload(endpoint.secret, timestamp, body).encode(), signature.encode()
            )
            for endpoint in endpoints
        )
        if not signature_valid:
            raise HTTPException(401, "Invalid webhook signature")
        state = await session.get(DemoState, "receiver")
        mode = state.mode if state else "healthy"
    if mode == "slow":
        await asyncio.sleep(request.app.state.settings.request_timeout + 2)
    if mode == "failing":
        return JSONResponse(
            {"accepted": False, "reason": "Simulated receiver failure"}, status_code=503
        )
    return JSONResponse({"accepted": True, "event_id": event_id})


router.include_router(protected)
router.include_router(public)
