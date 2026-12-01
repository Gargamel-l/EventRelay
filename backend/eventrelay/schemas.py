"""Validated request models shared by API endpoints."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectCreate(InputModel):
    name: str = Field(min_length=1, max_length=100)


class EndpointCreate(InputModel):
    project_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=8, max_length=2048)
    event_types: list[str] = Field(
        default_factory=lambda: ["*"], min_length=1, max_length=30
    )
    rate_limit_per_second: int = Field(default=5, ge=1, le=100)

    @field_validator("event_types")
    @classmethod
    def valid_event_types(cls, value: list[str]) -> list[str]:
        if any(not entry.strip() or len(entry) > 100 for entry in value):
            raise ValueError("Event types must contain 1 to 100 characters")
        return list(dict.fromkeys(entry.strip() for entry in value))


class EndpointPatch(InputModel):
    enabled: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    rate_limit_per_second: int | None = Field(default=None, ge=1, le=100)


class EventCreate(InputModel):
    project_id: str = Field(min_length=1, max_length=64)
    event_type: str = Field(
        min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$"
    )
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(
        default=None, min_length=1, max_length=128
    )


class DemoBurst(InputModel):
    project_id: str = Field(min_length=1, max_length=64)
    count: int = Field(default=10, ge=1, le=100)


class ReceiverMode(InputModel):
    mode: Literal["healthy", "failing", "slow"]
