"""API authentication, event acceptance and operational responses."""

import asyncio

import pytest
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import func, select, update

from eventrelay.delivery import Outcome, claim_delivery, finish_delivery
from eventrelay.models import Delivery, Event, Outbox, Project
from eventrelay.security import hash_api_key

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("route", ["/api/v1/session", "/api/v1/projects", "/metrics"])
async def test_operational_routes_require_admin(harness, route):
    assert (await harness.client.get(route)).status_code == 401
    assert (await harness.client.get(route, headers={"X-Admin-Token": "wrong"})).status_code == 401
    assert (await harness.client.get(route, headers=harness.admin)).status_code == 200


async def test_health_is_public_and_empty_overview_is_real(harness):
    assert (await harness.client.get("/health/live")).json() == {"status": "ok"}
    assert (await harness.client.get("/health/ready")).json() == {
        "status": "ok",
        "transport": "database",
    }
    overview = (await harness.client.get("/api/v1/overview", headers=harness.admin)).json()
    assert overview["totals"]["events"] == overview["totals"]["deliveries"] == 0
    assert overview["success_rate"] == overview["avg_latency_ms"] == 0
    assert len(overview["activity"]) == 24
    assert overview["recent_deliveries"] == []


async def test_project_keys_cannot_publish_across_projects_or_read_admin_routes(harness):
    first, second = await harness.project("First"), await harness.project("Second")
    body = {"project_id": first["id"], "event_type": "order.created", "payload": {}}
    key = {"X-API-Key": first["api_key"]}
    accepted = await harness.client.post("/api/v1/events", headers=key, json=body)
    assert accepted.status_code == 202
    denied = await harness.client.post(
        "/api/v1/events", headers=key, json={**body, "project_id": second["id"]}
    )
    assert denied.status_code == 401
    assert (await harness.client.get("/api/v1/events", headers=key)).status_code == 401
    assert (await harness.client.get("/api/v1/projects", headers=key)).status_code == 401
    assert (await harness.client.post("/api/v1/events", json=body)).status_code == 401
    async with harness.db.sessions() as session:
        stored = await session.get(Project, first["id"])
        assert stored.api_key_hash == hash_api_key(first["api_key"])
        assert first["api_key"] not in stored.api_key_hash
    listed = (await harness.client.get("/api/v1/projects", headers=harness.admin)).json()
    assert all("api_key" not in item and "api_key_hash" not in item for item in listed)


async def test_idempotency_is_canonical_and_scoped_to_project(harness):
    first, second = await harness.project("First"), await harness.project("Second")
    await harness.endpoint(first["id"])
    accepted = await harness.publish(
        first["id"], payload={"a": 1, "b": {"x": 2}}, idempotency_key="order-key"
    )
    duplicate = await harness.publish(
        first["id"], payload={"b": {"x": 2}, "a": 1}, idempotency_key="order-key"
    )
    assert accepted.status_code == 202 and duplicate.status_code == 200
    assert accepted.json()["duplicate"] is False and duplicate.json()["duplicate"] is True
    assert accepted.json()["event"]["id"] == duplicate.json()["event"]["id"]
    assert duplicate.json()["deliveries"] == 1
    assert (
        await harness.publish(first["id"], payload={"a": 2}, idempotency_key="order-key")
    ).status_code == 409
    assert (
        await harness.publish(
            first["id"],
            event_type="order.cancelled",
            payload={"a": 1, "b": {"x": 2}},
            idempotency_key="order-key",
        )
    ).status_code == 409
    assert (await harness.publish(second["id"], idempotency_key="order-key")).status_code == 202
    async with harness.db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Event)) == 2
        assert await session.scalar(select(func.count()).select_from(Delivery)) == 1
        assert await session.scalar(select(func.count()).select_from(Outbox)) == 1


async def test_concurrent_idempotency_creates_one_event_and_one_fanout(harness):
    project = await harness.project()
    await harness.endpoint(project["id"])
    results = await asyncio.gather(
        *(
            harness.publish(project["id"], idempotency_key="same-concurrent-request")
            for _ in range(6)
        )
    )
    assert sorted(response.status_code for response in results) == [200] * 5 + [202]
    assert len({response.json()["event"]["id"] for response in results}) == 1
    async with harness.db.sessions() as session:
        for model in (Event, Delivery, Outbox):
            assert await session.scalar(select(func.count()).select_from(model)) == 1


async def test_event_fanout_is_snapshot_of_matching_enabled_endpoints(harness):
    project = await harness.project()
    wildcard = await harness.endpoint(project["id"], name="All")
    matching = await harness.endpoint(project["id"], name="Orders", event_types=["order.created"])
    await harness.endpoint(project["id"], name="Invoices", event_types=["invoice.created"])
    disabled = await harness.endpoint(project["id"], name="Disabled")
    await harness.client.patch(
        f"/api/v1/endpoints/{disabled['id']}", headers=harness.admin, json={"enabled": False}
    )
    other_project = await harness.project("Other tenant")
    await harness.endpoint(other_project["id"])
    result = await harness.publish(project["id"], idempotency_key="snapshot")
    assert result.status_code == 202 and result.json()["deliveries"] == 2
    await harness.endpoint(project["id"], name="Created after acceptance")
    duplicate = await harness.publish(project["id"], idempotency_key="snapshot")
    assert duplicate.json()["deliveries"] == 2
    async with harness.db.sessions() as session:
        deliveries = (await session.scalars(select(Delivery))).all()
        outboxes = (await session.scalars(select(Outbox))).all()
        assert {item.endpoint_id for item in deliveries} == {wildcard["id"], matching["id"]}
        assert {item.delivery_id for item in outboxes} == {item.id for item in deliveries}
        assert all(item.sent_at is None for item in outboxes)
    listed = (await harness.client.get("/api/v1/endpoints", headers=harness.admin)).json()
    assert all("secret" not in item for item in listed)


async def test_outbox_insert_failure_rolls_back_event_and_all_deliveries(harness):
    project = await harness.project()
    await harness.endpoint(project["id"])
    await harness.endpoint(project["id"], name="Second receiver")

    def fail_outbox(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("INSERT INTO OUTBOX"):
            raise RuntimeError("Injected outbox write failure")

    sqlalchemy_event.listen(harness.db.engine.sync_engine, "before_cursor_execute", fail_outbox)
    try:
        result = await harness.publish(project["id"], idempotency_key="transaction-failure")
        assert result.status_code == 500
    finally:
        sqlalchemy_event.remove(harness.db.engine.sync_engine, "before_cursor_execute", fail_outbox)
    async with harness.db.sessions() as session:
        for model in (Event, Delivery, Outbox):
            assert await session.scalar(select(func.count()).select_from(model)) == 0
    retried = await harness.publish(project["id"], idempotency_key="transaction-failure")
    assert retried.status_code == 202 and retried.json()["deliveries"] == 2


async def test_header_idempotency_validation_and_payload_limit(harness):
    project = await harness.project()
    body = {"project_id": project["id"], "event_type": "order.created", "payload": {}}
    headers = {**harness.admin, "Idempotency-Key": "from-header"}
    assert (
        await harness.client.post("/api/v1/events", headers=headers, json=body)
    ).status_code == 202
    assert (
        await harness.client.post("/api/v1/events", headers=headers, json=body)
    ).status_code == 200
    assert (
        await harness.client.post(
            "/api/v1/events", headers=headers, json={**body, "idempotency_key": "different"}
        )
    ).status_code == 422
    assert (
        await harness.client.post(
            "/api/v1/events",
            headers=harness.admin,
            json={**body, "payload": {"text": "x" * (256 * 1024)}},
        )
    ).status_code == 413


async def test_active_delivery_cannot_be_replayed_and_demo_is_explicit(harness):
    _, _, _, delivery = await harness.pending()
    assert (
        await harness.client.post(
            f"/api/v1/deliveries/{delivery['id']}/replay", headers=harness.admin
        )
    ).status_code == 409
    assert (
        await harness.client.post("/api/v1/demo/seed", headers=harness.admin)
    ).status_code == 404
    assert (await harness.client.post("/demo/receiver", json={})).status_code == 404


async def test_startup_requires_an_explicit_admin_token(harness_factory):
    with pytest.raises(RuntimeError, match="EVENTRELAY_ADMIN_TOKEN"):
        async with harness_factory(admin_token=""):
            pytest.fail("Application must not start without its administrator credential")


async def test_lists_and_counts_are_scoped_to_the_requested_project(harness):
    first = await harness.project("First")
    second = await harness.project("Second")
    first_endpoint = await harness.endpoint(first["id"])
    await harness.endpoint(first["id"], name="Another receiver")
    await harness.endpoint(second["id"])
    for _ in range(2):
        assert (await harness.publish(first["id"])).status_code == 202
    assert (await harness.publish(second["id"])).status_code == 202
    first_deliveries = await harness.deliveries(first["id"])
    second_delivery = (await harness.deliveries(second["id"]))[0]
    dead_delivery = first_deliveries[0]
    async with harness.db.sessions() as session, session.begin():
        await session.execute(
            update(Delivery)
            .where(Delivery.id.in_([dead_delivery["id"], second_delivery["id"]]))
            .values(status="dead")
        )

    projects = (await harness.client.get("/api/v1/projects", headers=harness.admin)).json()
    counts = {
        project["id"]: (project["endpoint_count"], project["event_count"]) for project in projects
    }
    assert counts == {first["id"]: (2, 2), second["id"]: (1, 1)}

    endpoints = await harness.client.get(
        "/api/v1/endpoints", headers=harness.admin, params={"project_id": first["id"]}
    )
    assert endpoints.status_code == 200
    assert len(endpoints.json()) == 2
    assert first_endpoint["id"] in {endpoint["id"] for endpoint in endpoints.json()}
    assert all(endpoint["project_id"] == first["id"] for endpoint in endpoints.json())

    events = await harness.client.get(
        "/api/v1/events",
        headers=harness.admin,
        params={"project_id": first["id"], "limit": 1},
    )
    assert events.status_code == 200
    assert len(events.json()) == 1
    assert events.json()[0]["project_id"] == first["id"]
    assert events.json()[0]["delivery_count"] == 2

    deliveries = await harness.client.get(
        "/api/v1/deliveries",
        headers=harness.admin,
        params={"project_id": first["id"], "status": "dead", "limit": 1},
    )
    assert deliveries.status_code == 200
    assert [delivery["id"] for delivery in deliveries.json()] == [dead_delivery["id"]]


async def test_overview_and_metrics_include_only_the_expected_deliveries(harness):
    first, _, _, succeeded = await harness.pending()
    second = await harness.project("Second")
    await harness.endpoint(second["id"])
    assert (await harness.publish(first["id"])).status_code == 202
    assert (await harness.publish(second["id"])).status_code == 202
    failed = (await harness.deliveries(second["id"]))[0]
    for delivery, outcome in [
        (succeeded, Outcome(204, None, "", 12.5, False)),
        (failed, Outcome(400, "Receiver returned HTTP 400", "", 42.5, False)),
    ]:
        claim = await claim_delivery(harness.db, harness.settings, delivery["id"])
        assert claim is not None
        assert await finish_delivery(harness.db, harness.settings, claim, outcome)

    response = await harness.client.get(
        "/api/v1/overview", headers=harness.admin, params={"project_id": first["id"]}
    )
    assert response.status_code == 200
    overview = response.json()
    assert overview["totals"] == {
        "succeeded": 1,
        "pending": 1,
        "retry": 0,
        "in_flight": 0,
        "dead": 0,
        "deliveries": 2,
        "events": 2,
    }
    assert overview["success_rate"] == 100
    assert overview["avg_latency_ms"] == 12.5
    assert len(overview["activity"]) == 24
    assert sum(bucket["succeeded"] for bucket in overview["activity"]) == 1
    assert sum(bucket["pending"] for bucket in overview["activity"]) == 1
    assert sum(bucket["failed"] for bucket in overview["activity"]) == 0
    assert len(overview["recent_deliveries"]) == 2
    assert all(delivery["project_id"] == first["id"] for delivery in overview["recent_deliveries"])

    overview = (await harness.client.get("/api/v1/overview", headers=harness.admin)).json()
    assert overview["totals"]["deliveries"] == overview["totals"]["events"] == 3
    assert overview["success_rate"] == 50
    assert overview["avg_latency_ms"] == 27.5

    metrics = await harness.client.get("/metrics", headers=harness.admin)
    assert metrics.status_code == 200
    lines = metrics.text.splitlines()
    assert 'eventrelay_deliveries{status="pending"} 1' in lines
    assert 'eventrelay_deliveries{status="succeeded"} 1' in lines
    assert 'eventrelay_deliveries{status="dead"} 1' in lines
    assert "eventrelay_recorded_attempts 2" in lines
    assert "eventrelay_attempt_duration_ms 27.500" in lines


async def test_concurrent_idempotency_with_different_payloads_rejects_one_request(harness):
    project = await harness.project()
    await harness.endpoint(project["id"])
    responses = await asyncio.gather(
        *(
            harness.publish(project["id"], idempotency_key="same-key", payload={"value": value})
            for value in [1, 2]
        )
    )

    assert sorted(response.status_code for response in responses) == [202, 409]
    async with harness.db.sessions() as session:
        for model in (Event, Delivery, Outbox):
            assert await session.scalar(select(func.count()).select_from(model)) == 1
