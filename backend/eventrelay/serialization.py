"""Public API response shapes that exclude secrets."""

from datetime import UTC, datetime
from typing import Any

from .models import Attempt, Delivery, Endpoint, Event


def iso(value: float | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value, UTC).isoformat()


def endpoint_dict(row: Endpoint) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "url": row.url,
        "event_types": row.event_types,
        "enabled": row.enabled,
        "rate_limit_per_second": row.rate_limit_per_second,
        "created_at": iso(row.created_at),
    }


def event_dict(row: Event) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "event_type": row.event_type,
        "payload": row.payload,
        "created_at": iso(row.created_at),
    }


def delivery_dict(row: Delivery) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "event_id": row.event_id,
        "endpoint_id": row.endpoint_id,
        "status": row.status,
        "attempts": row.attempts,
        "replay_count": row.replay_count,
        "last_status_code": row.last_status_code,
        "last_error": row.last_error,
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
        "due_at": iso(row.due_at),
    }


def attempt_dict(row: Attempt) -> dict[str, Any]:
    return {
        "id": row.id,
        "number": row.number,
        "status_code": row.status_code,
        "error": row.error,
        "duration_ms": row.duration_ms,
        "response_body": row.response_body,
        "started_at": iso(row.started_at),
        "completed_at": iso(row.completed_at),
    }
