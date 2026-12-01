"""Environment-based configuration; production secrets have no default."""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EVENTRELAY_",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = "sqlite+aiosqlite:///./eventrelay.db"
    rabbitmq_url: str = ""
    admin_token: str = ""
    allow_private_urls: bool = False
    demo_mode: bool = False
    embedded_worker: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    poll_interval: float = Field(default=0.5, ge=0.05, le=60)
    lease_seconds: float = Field(default=60, ge=5, le=3600)
    request_timeout: float = Field(default=10, ge=0.1, le=120)
    max_attempts: int = Field(default=5, ge=1, le=30)
    retry_base_seconds: float = Field(default=2, ge=0.05, le=3600)
    max_retry_seconds: float = Field(default=300, ge=1, le=86400)
    frontend_dist: str = "frontend/dist"
    worker_concurrency: int = Field(default=8, ge=1, le=128)
    demo_receiver_url: str = "http://127.0.0.1:8000/demo/receiver"

    @field_validator("admin_token")
    @classmethod
    def validate_token(cls, value: str) -> str:
        if value and len(value) < 24:
            raise ValueError(
                "EVENTRELAY_ADMIN_TOKEN must contain at least 24 characters"
            )
        return value
