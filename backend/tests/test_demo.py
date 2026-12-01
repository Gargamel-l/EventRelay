"""Demo event delivery and receiver modes."""

import hashlib
import hmac
import json
import time

import httpx
import pytest
from sqlalchemy import func, select, update

from eventrelay.delivery import process_one
from eventrelay.models import Attempt, Delivery, Endpoint, Event, Outbox, Project

pytestmark = pytest.mark.anyio


@pytest.fixture
async def demo(harness_factory):
    async with harness_factory(
        demo_mode=True, demo_receiver_url="http://testserver/demo/receiver", request_timeout=5
    ) as instance:
        yield instance


async def seed(demo):
    response = await demo.client.post("/api/v1/demo/seed", headers=demo.admin)
    assert response.status_code == 200, response.text
    return response.json()


async def make_due(demo, delivery_id):
    async with demo.db.sessions() as session, session.begin():
        row = await session.get(Delivery, delivery_id)
        row.due_at = time.time() - 1
        await session.execute(
            update(Endpoint).where(Endpoint.id == row.endpoint_id).values(next_slot_at=0)
        )
        await session.execute(
            update(Outbox).where(Outbox.delivery_id == row.id).values(available_at=row.due_at)
        )


async def test_seed_is_idempotent_and_does_not_invent_delivery_history(demo):
    assert (await demo.client.post("/api/v1/demo/seed")).status_code == 401
    first, second = await seed(demo), await seed(demo)
    assert first["project_id"] == second["project_id"]
    assert first["endpoint_id"] == second["endpoint_id"]
    async with demo.db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Project)) == 1
        assert await session.scalar(select(func.count()).select_from(Endpoint)) == 1
        assert await session.scalar(select(func.count()).select_from(Event)) == 6
        assert await session.scalar(select(func.count()).select_from(Outbox)) == 6
        assert await session.scalar(select(func.count()).select_from(Attempt)) == 0
        rows = (await session.scalars(select(Delivery))).all()
        assert len(rows) == 6 and all(row.status == "pending" and row.attempts == 0 for row in rows)
    overview = (
        await demo.client.get(
            "/api/v1/overview", headers=demo.admin, params={"project_id": first["project_id"]}
        )
    ).json()
    assert overview["totals"]["pending"] == 6
    assert overview["totals"]["succeeded"] == overview["totals"]["dead"] == 0


async def test_worker_calls_real_signed_demo_receiver_and_recovers_after_failure(demo):
    seeded = await seed(demo)
    rows = await demo.deliveries(seeded["project_id"])
    healthy_id, recovering_id = rows[0]["id"], rows[1]["id"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=demo.app)) as receiver:
        assert await process_one(demo.db, demo.settings, healthy_id, receiver)
        detail = (
            await demo.client.get(f"/api/v1/deliveries/{healthy_id}", headers=demo.admin)
        ).json()
        assert detail["delivery"]["status"] == "succeeded"
        assert detail["attempts"][0]["status_code"] == 200
        assert json.loads(detail["attempts"][0]["response_body"])["accepted"] is True

        response = await demo.client.post(
            "/api/v1/demo/receiver", headers=demo.admin, json={"mode": "failing"}
        )
        assert response.status_code == 200
        assert (await demo.client.get("/api/v1/demo/receiver", headers=demo.admin)).json() == {
            "mode": "failing"
        }
        await make_due(demo, recovering_id)
        assert await process_one(demo.db, demo.settings, recovering_id, receiver)
        detail = (
            await demo.client.get(f"/api/v1/deliveries/{recovering_id}", headers=demo.admin)
        ).json()
        assert detail["delivery"]["status"] == "retry"
        assert [attempt["status_code"] for attempt in detail["attempts"]] == [503]

        await demo.client.post(
            "/api/v1/demo/receiver", headers=demo.admin, json={"mode": "healthy"}
        )
        await make_due(demo, recovering_id)
        assert await process_one(demo.db, demo.settings, recovering_id, receiver)
    detail = (
        await demo.client.get(f"/api/v1/deliveries/{recovering_id}", headers=demo.admin)
    ).json()
    assert detail["delivery"]["status"] == "succeeded"
    assert [attempt["status_code"] for attempt in detail["attempts"]] == [503, 200]
    async with demo.db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Attempt)) == 3


async def test_demo_receiver_rejects_tampered_body_and_stale_or_invalid_timestamps(demo):
    seeded = await seed(demo)
    row = (await demo.deliveries(seeded["project_id"]))[0]
    async with demo.db.sessions() as session:
        endpoint = await session.get(Endpoint, seeded["endpoint_id"])
        secret = endpoint.secret
    body = json.dumps({"id": row["event_id"], "payload": {"message": "original"}}).encode()

    def headers(timestamp):
        signature = (
            "v1="
            + hmac.new(
                secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
            ).hexdigest()
        )
        return {
            "Content-Type": "application/json",
            "X-EventRelay-Id": row["event_id"],
            "X-EventRelay-Endpoint": endpoint.id,
            "X-EventRelay-Timestamp": timestamp,
            "X-EventRelay-Signature": signature,
        }

    valid_headers = headers(str(int(time.time())))
    assert (
        await demo.client.post("/demo/receiver", headers=valid_headers, content=body)
    ).status_code == 200
    assert (
        await demo.client.post(
            "/demo/receiver", headers=valid_headers, content=body.replace(b"original", b"tampered")
        )
    ).status_code == 401
    assert (
        await demo.client.post(
            "/demo/receiver",
            headers={**valid_headers, "X-EventRelay-Signature": "invalid"},
            content=body,
        )
    ).status_code == 401
    for timestamp in [
        str(int(time.time()) - 601),
        str(int(time.time()) + 601),
        "nan",
        "inf",
        "invalid",
    ]:
        assert (
            await demo.client.post("/demo/receiver", headers=headers(timestamp), content=body)
        ).status_code == 401


async def test_burst_cycles_event_types_and_preserves_sequence(demo):
    project = await demo.project()
    await demo.endpoint(project["id"], url=demo.settings.demo_receiver_url)
    response = await demo.client.post(
        "/api/v1/demo/burst",
        headers=demo.admin,
        json={"project_id": project["id"], "count": 5},
    )
    assert response.status_code == 200 and response.json() == {"created": 5}

    async with demo.db.sessions() as session:
        events = (await session.scalars(select(Event))).all()
        assert await session.scalar(select(func.count()).select_from(Delivery)) == 5
        assert await session.scalar(select(func.count()).select_from(Outbox)) == 5
    events = sorted(events, key=lambda event: event.payload["sequence"])
    assert [event.payload["sequence"] for event in events] == [1, 2, 3, 4, 5]
    assert [event.event_type for event in events] == [
        "order.created",
        "payment.completed",
        "report.ready",
        "order.created",
        "payment.completed",
    ]
    assert all(event.project_id == project["id"] for event in events)
    assert all(event.payload["source"] == "demo burst" for event in events)
    assert all(event.payload["reference"].startswith("EVT-") for event in events)
