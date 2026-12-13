"""Application configuration, validated at startup.

All settings use the ``AFR_`` prefix. Invalid configuration fails fast with a
clear error instead of starting a half-configured service.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AFR_", env_file=".env", extra="ignore")

    database_url: str = Field(..., description="SQLAlchemy URL, postgresql+psycopg://...")
    environment: str = Field("development", pattern="^(development|test|production)$")
    log_level: str = Field("INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")

    # Limits
    max_request_bytes: int = Field(1_048_576, ge=1024, le=50 * 1_048_576)
    max_batch_events: int = Field(500, ge=1, le=10_000)
    max_metadata_bytes: int = Field(16_384, ge=256, le=1_048_576)
    max_query_limit: int = Field(500, ge=10, le=5000)
    max_reconstruct_events: int = Field(20_000, ge=100, le=500_000)

    # Rate limiting (token bucket per API key)
    rate_limit_per_second: float = Field(50.0, gt=0)
    rate_limit_burst: int = Field(200, ge=1)

    # Status derivation and detection thresholds
    run_stale_after_s: int = Field(300, ge=5)
    detection_interval_s: int = Field(30, ge=1)
    detection_enabled: bool = True
    detection_lookback_hours: int = Field(24, ge=1)
    repeated_failure_threshold: int = Field(3, ge=2)
    excessive_retry_threshold: int = Field(5, ge=1)
    tool_timeout_s: int = Field(120, ge=1)
    long_operation_s: int = Field(600, ge=1)
    heartbeat_timeout_s: int = Field(180, ge=5)
    error_rate_threshold: float = Field(0.5, gt=0, le=1)
    error_rate_min_operations: int = Field(10, ge=1)
    auth_failure_threshold: int = Field(3, ge=1)
    token_growth_ratio: float = Field(3.0, gt=1)
    token_growth_min_calls: int = Field(5, ge=3)
    run_token_budget: int = Field(200_000, ge=1)
    approval_wait_s: int = Field(900, ge=1)
    idle_gap_s: int = Field(900, ge=1)

    # Retention
    retention_days: int = Field(30, ge=1, le=3650)
    retention_interval_s: int = Field(3600, ge=10)

    # SSE
    sse_keepalive_s: int = Field(15, ge=1)
    sse_max_clients: int = Field(50, ge=1)

    # Static frontend (optional; built Vite output)
    frontend_dist: str | None = None
    # Comma-separated browser origins allowed to call the API.
    # Leave empty when the dashboard and API share one origin.
    cors_origins: str = ""

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, v: str) -> str:
        if not v.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("database_url must be a PostgreSQL URL (postgresql+psycopg://...)")
        if v.startswith("postgresql://"):
            v = "postgresql+psycopg://" + v[len("postgresql://"):]
        return v

    @model_validator(mode="after")
    def _consistency(self) -> "Settings":
        if self.heartbeat_timeout_s > self.run_stale_after_s * 10:
            raise ValueError("heartbeat_timeout_s is unreasonably larger than run_stale_after_s")
        return self

    def thresholds(self) -> dict[str, float | int]:
        keys = [
            "run_stale_after_s", "repeated_failure_threshold", "excessive_retry_threshold",
            "tool_timeout_s", "long_operation_s", "heartbeat_timeout_s", "error_rate_threshold",
            "error_rate_min_operations", "auth_failure_threshold", "token_growth_ratio",
            "token_growth_min_calls", "run_token_budget", "approval_wait_s", "idle_gap_s",
        ]
        return {k: getattr(self, k) for k in keys}


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
