"""Failure recovery, duplicate wakeups and retry budgets with no real outbound HTTP."""

import asyncio
import hashlib
import hmac
import json
import time

import httpx
import pytest
from sqlalchemy import select, update

from eventrelay.delivery import (
    Outcome,
    claim_delivery,
    finish_delivery,
    process_one,
    recover_expired_leases,
)
from eventrelay.models import Attempt, Delivery, Endpoint, Outbox

pytestmark = pytest.mark.anyio


async def force_due(db, delivery_id):
    """Advance durable schedule instead of using wall-clock sleeps in retry tests."""
    async with db.sessions() as session, session.begin():
        delivery = await session.get(Delivery, delivery_id)
        delivery.due_at = time.time() - 1
        endpoint = await session.get(Endpoint, delivery.endpoint_id)
        endpoint.next_slot_at = 0
        await session.execute(
            update(Outbox)
            .where(Outbox.delivery_id == delivery_id)
            .values(available_at=delivery.due_at)
        )


async def state(db, delivery_id):
    async with db.sessions() as session:
        delivery = await session.get(Delivery, delivery_id)
        attempts = (
            await session.scalars(
                select(Attempt).where(Attempt.delivery_id == delivery_id).order_by(Attempt.number)
            )
        ).all()
        outbox = await session.scalar(select(Outbox).where(Outbox.delivery_id == delivery_id))
        return delivery, attempts, outbox


async def test_success_signs_exact_utf8_payload_and_cannot_be_sent_again(harness):
    project = await harness.project()
    endpoint = await harness.endpoint(project["id"])
    payload = {"message": "Событие принято", "emoji": "🐈"}
    response = await harness.publish(project["id"], payload=payload)
    assert response.status_code == 202
    event = response.json()["event"]
    delivery = (await harness.deliveries(project["id"]))[0]
    requests = []

    async def receive(request):
        requests.append(request)
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
        assert not await process_one(harness.db, harness.settings, delivery["id"], client)
    assert len(requests) == 1
    request = requests[0]
    timestamp = request.headers["X-EventRelay-Timestamp"]
    expected = (
        "v1="
        + hmac.new(
            endpoint["secret"].encode(), timestamp.encode() + b"." + request.content, hashlib.sha256
        ).hexdigest()
    )
    assert hmac.compare_digest(request.headers["X-EventRelay-Signature"], expected)
    assert request.headers["X-EventRelay-Id"] == event["id"]
    assert request.headers["X-EventRelay-Delivery"] == delivery["id"]
    assert request.headers["X-EventRelay-Attempt"] == "1"
    assert json.loads(request.content)["payload"] == payload
    assert "Событие принято".encode() in request.content
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "succeeded" and current.attempts == current.cycle_attempts == 1
    assert current.claim_token is None and current.lease_until is None
    assert len(attempts) == 1 and attempts[0].status_code == 204


async def test_failure_retry_success_updates_schedule_and_preserves_attempt_history(harness):
    _, _, _, delivery = await harness.pending()
    responses = iter([503, 200])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(next(responses), text="receiver response")
        )
    ) as client:
        before = time.time()
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
        current, attempts, outbox = await state(harness.db, delivery["id"])
        assert current.status == "retry" and current.attempts == 1
        assert current.due_at > before and outbox.available_at == current.due_at
        assert outbox.sent_at is None and attempts[0].status_code == 503
        # A future schedule prevents another attempt even on a slow test host.
        future = time.time() + 60
        async with harness.db.sessions() as session, session.begin():
            await session.execute(
                update(Delivery).where(Delivery.id == delivery["id"]).values(due_at=future)
            )
            await session.execute(
                update(Outbox)
                .where(Outbox.delivery_id == delivery["id"])
                .values(available_at=future)
            )
        assert not await process_one(harness.db, harness.settings, delivery["id"], client)
        await force_due(harness.db, delivery["id"])
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "succeeded" and current.last_error is None
    assert [attempt.number for attempt in attempts] == [1, 2]
    assert [attempt.status_code for attempt in attempts] == [503, 200]


async def test_exhausted_budget_dead_letter_replay_gets_fresh_budget(harness):
    _, _, _, delivery = await harness.pending()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    ) as client:
        for _ in range(harness.settings.max_attempts):
            await force_due(harness.db, delivery["id"])
            assert await process_one(harness.db, harness.settings, delivery["id"], client)
        current, attempts, _ = await state(harness.db, delivery["id"])
        assert current.status == "dead" and current.cycle_attempts == 2
        assert len(attempts) == 2
        response = await harness.client.post(
            f"/api/v1/deliveries/{delivery['id']}/replay", headers=harness.admin
        )
        assert response.status_code == 200 and response.json()["replay_count"] == 1
        current, _, outbox = await state(harness.db, delivery["id"])
        assert current.status == "pending" and current.cycle_attempts == 0
        assert current.attempts == 2 and outbox.sent_at is None
        await force_due(harness.db, delivery["id"])
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
        current, _, _ = await state(harness.db, delivery["id"])
        assert current.status == "retry" and current.cycle_attempts == 1
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200))
    ) as client:
        await force_due(harness.db, delivery["id"])
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "succeeded" and current.attempts == 4
    assert [attempt.number for attempt in attempts] == [1, 2, 3, 4]


@pytest.mark.parametrize("status", [301, 302, 400, 401, 403, 404, 422])
async def test_permanent_http_failure_does_not_retry_or_follow_redirects(harness, status):
    _, _, _, delivery = await harness.pending()
    calls = []

    async def receive(request):
        calls.append(str(request.url))
        return httpx.Response(status, headers={"Location": "http://127.0.0.1:9800/private"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(receive), follow_redirects=True
    ) as client:
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "dead" and current.last_status_code == status
    assert len(calls) == len(attempts) == 1


async def test_receiver_retry_after_is_honored_and_response_body_is_bounded(harness):
    _, _, _, delivery = await harness.pending()
    before = time.time()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "12"}, text="x" * 10000)
        )
    ) as client:
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "retry" and current.due_at >= before + 12
    assert len(attempts[0].response_body.encode()) <= 2048


async def test_network_timeout_is_retryable_and_remote_result_is_unknown(harness):
    _, _, _, delivery = await harness.pending()

    def timeout(request):
        raise httpx.ReadTimeout("sensitive response text", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        assert await process_one(harness.db, harness.settings, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "retry" and current.last_status_code is None
    assert "unknown" in current.last_error.lower()
    assert "sensitive" not in attempts[0].error


async def test_duplicate_concurrent_claims_send_only_once(harness):
    _, _, _, delivery = await harness.pending()
    calls = []

    async def receive(request):
        calls.append(request)
        await asyncio.sleep(0.03)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        results = await asyncio.gather(
            *(process_one(harness.db, harness.settings, delivery["id"], client) for _ in range(8))
        )
    assert results.count(True) == 1 and len(calls) == 1
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "succeeded" and current.attempts == len(attempts) == 1


async def test_expired_lease_is_recovered_and_stale_completion_is_fenced(harness):
    _, _, _, delivery = await harness.pending()
    old_claim = await claim_delivery(harness.db, harness.settings, delivery["id"])
    assert old_claim is not None
    async with harness.db.sessions() as session, session.begin():
        await session.execute(
            update(Delivery)
            .where(Delivery.id == delivery["id"])
            .values(lease_until=time.time() - 1)
        )
        await session.execute(
            update(Endpoint).where(Endpoint.id == old_claim.endpoint_id).values(next_slot_at=0)
        )
        await session.execute(
            update(Outbox).where(Outbox.delivery_id == delivery["id"]).values(sent_at=time.time())
        )
    assert await recover_expired_leases(harness.db, harness.settings) == 1
    current, attempts, outbox = await state(harness.db, delivery["id"])
    assert current.status == "retry" and outbox.sent_at is None
    assert attempts[0].number == 1 and "unknown" in attempts[0].error.lower()
    new_claim = await claim_delivery(harness.db, harness.settings, delivery["id"])
    assert new_claim is not None and new_claim.token != old_claim.token
    outcome = Outcome(200, None, "ok", 1.0, False)
    assert not await finish_delivery(harness.db, harness.settings, old_claim, outcome)
    assert await finish_delivery(harness.db, harness.settings, new_claim, outcome)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "succeeded" and [item.number for item in attempts] == [1, 2]
    assert await recover_expired_leases(harness.db, harness.settings) == 0


async def test_repeated_worker_crashes_eventually_exhaust_retry_budget(harness):
    _, _, _, delivery = await harness.pending()
    for number in range(1, harness.settings.max_attempts + 1):
        await force_due(harness.db, delivery["id"])
        claim = await claim_delivery(harness.db, harness.settings, delivery["id"])
        assert claim is not None and claim.number == number
        async with harness.db.sessions() as session, session.begin():
            await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery["id"])
                .values(lease_until=time.time() - 1)
            )
        assert await recover_expired_leases(harness.db, harness.settings) == 1
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert current.status == "dead" and current.attempts == harness.settings.max_attempts
    assert len(attempts) == harness.settings.max_attempts
    assert await claim_delivery(harness.db, harness.settings, delivery["id"]) is None


async def test_endpoint_rate_limit_does_not_block_another_endpoint_or_consume_attempt(harness):
    project = await harness.project()
    first = await harness.endpoint(project["id"], event_types=["first"], rate_limit_per_second=1)
    second = await harness.endpoint(project["id"], event_types=["second"], rate_limit_per_second=1)
    for event_type in ["first", "first", "second"]:
        assert (await harness.publish(project["id"], event_type=event_type)).status_code == 202
    deliveries = await harness.deliveries(project["id"])
    first_ids = [item["id"] for item in deliveries if item["endpoint_id"] == first["id"]]
    second_id = next(item["id"] for item in deliveries if item["endpoint_id"] == second["id"])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200))
    ) as client:
        assert await process_one(harness.db, harness.settings, first_ids[0], client)
        assert not await process_one(harness.db, harness.settings, first_ids[1], client)
        assert await process_one(harness.db, harness.settings, second_id, client)
    waiting, attempts, outbox = await state(harness.db, first_ids[1])
    assert waiting.status == "pending" and waiting.attempts == waiting.cycle_attempts == 0
    assert attempts == [] and waiting.due_at > time.time()
    assert outbox.available_at == waiting.due_at and outbox.sent_at is None


@pytest.mark.parametrize("delivery_status", ["pending", "retry"])
@pytest.mark.parametrize("endpoint_busy", ["in_flight", "rate_limited"])
async def test_busy_endpoint_defers_delivery_without_consuming_attempt(
    harness,
    delivery_status,
    endpoint_busy,
):
    project, endpoint, _, first_delivery = await harness.pending()
    if endpoint_busy == "in_flight":
        assert await claim_delivery(harness.db, harness.settings, first_delivery["id"]) is not None

    assert (await harness.publish(project["id"])).status_code == 202
    deliveries = await harness.deliveries(project["id"])
    delivery_id = next(item["id"] for item in deliveries if item["id"] != first_delivery["id"])
    attempt_count = 1 if delivery_status == "retry" else 0
    busy_until = time.time() + 60
    async with harness.db.sessions() as session, session.begin():
        await session.execute(
            update(Endpoint).where(Endpoint.id == endpoint["id"]).values(next_slot_at=busy_until)
        )
        if endpoint_busy == "in_flight":
            await session.execute(
                update(Delivery)
                .where(Delivery.id == first_delivery["id"])
                .values(lease_until=busy_until)
            )
        await session.execute(
            update(Delivery)
            .where(Delivery.id == delivery_id)
            .values(status=delivery_status, attempts=attempt_count, cycle_attempts=attempt_count)
        )
        await session.execute(
            update(Outbox).where(Outbox.delivery_id == delivery_id).values(sent_at=time.time())
        )

    before_claim = time.time()
    assert await claim_delivery(harness.db, harness.settings, delivery_id) is None
    after_claim = time.time()

    delivery, attempts, outbox = await state(harness.db, delivery_id)
    assert delivery.status == delivery_status
    assert delivery.attempts == delivery.cycle_attempts == attempt_count
    assert delivery.claim_token is None and delivery.lease_until is None
    assert attempts == []
    assert outbox.sent_at is None and outbox.available_at == delivery.due_at
    if endpoint_busy == "in_flight":
        assert before_claim <= delivery.due_at <= after_claim + harness.settings.poll_interval
        assert delivery.due_at < busy_until
    else:
        assert delivery.due_at == busy_until


async def test_worker_revalidates_target_before_any_http_request(harness):
    _, _, _, delivery = await harness.pending()
    strict = harness.settings.model_copy(update={"allow_private_urls": False})
    calls = []

    async def receive(request):
        calls.append(request)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as client:
        assert await process_one(harness.db, strict, delivery["id"], client)
    current, attempts, _ = await state(harness.db, delivery["id"])
    assert calls == [] and current.status == "dead"
    assert "Target rejected" in attempts[0].error
