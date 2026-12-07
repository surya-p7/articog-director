"""Application settings. Everything configurable comes from DIRECTOR_* environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DIRECTOR_", env_file=".env", extra="ignore", populate_by_name=True
    )

    env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    log_json: bool = True
    metrics_enabled: bool = False
    metrics_token: SecretStr | None = None
    cors_origins: str = ""
    max_request_bytes: int = Field(default=131072, ge=1024, le=1048576)
    request_body_timeout_s: float = Field(default=10, gt=0, le=60, allow_inf_nan=False)

    # Auth: "tenant:key,tenant2:key2". Empty is only allowed in local/test.
    api_keys: str = ""

    # LLM
    llm_provider: Literal["fake", "anthropic", "openai", "openrouter"] = "fake"
    llm_model: str = "claude-sonnet-5-5"
    llm_base_url: str | None = Field(
        default=None, validation_alias=AliasChoices("DIRECTOR_LLM_BASE_URL", "OPENAI_BASE_URL")
    )
    llm_response_format: Literal["json_schema", "json_object", "text"] = "json_schema"
    llm_reasoning: bool | None = None
    llm_timeout_s: float = Field(default=90.0, gt=0, allow_inf_nan=False)
    llm_max_retries: int = Field(default=2, ge=0, le=10)  # transport-level retries inside the provider SDK
    llm_max_attempts: int = Field(default=3, ge=1, le=10)  # output-repair attempts (invalid JSON / failed validation)
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("DIRECTOR_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY")
    )
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("DIRECTOR_OPENAI_API_KEY", "OPENAI_API_KEY")
    )
    openrouter_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("DIRECTOR_OPENROUTER_API_KEY", "OPENROUTER_API_KEY")
    )

    # Prompt engine
    prompt_version: Literal["v1", "v2"] = "v1"
    quality_review: Literal["off", "auto", "always"] = "off"
    asset_inspection: bool = False
    plan_timeout_s: float = Field(default=180.0, gt=0, allow_inf_nan=False)
    plan_max_llm_calls: int = Field(default=12, ge=2, le=30)
    plan_max_output_tokens: int = Field(default=48000, ge=8000, le=200000)
    default_duration_seconds: int = Field(default=15, ge=2, le=120)
    max_duration_seconds: int = Field(default=120, ge=4, le=120)
    max_shots: int = Field(default=12, ge=1, le=60)

    admission_enabled: bool = False
    tenant_requests_per_minute: int = Field(default=20, ge=1, le=10000)
    tenant_concurrency: int = Field(default=2, ge=1, le=1000)
    global_concurrency: int = Field(default=16, ge=1, le=10000)

    storage_backend: Literal["memory", "postgres"] = "memory"
    database_url: SecretStr | None = None
    database_pool_min: int = Field(default=1, ge=1, le=50)
    database_pool_max: int = Field(default=10, ge=1, le=100)
    database_timeout_s: float = Field(default=5.0, gt=0, le=60, allow_inf_nan=False)

    # Articog gateway (dispatch comes in the next phase)
    gateway_base_url: str | None = None
    gateway_api_key: SecretStr | None = None

    # Operator-only evaluation CLI, never used for customer dispatch.
    muapi_api_key: SecretStr | None = None
    artifact_allowed_hosts: str = ""

    @property
    def api_key_map(self) -> dict[str, str]:
        """Maps API key -> tenant id."""
        mapping: dict[str, str] = {}
        for item in (part.strip() for part in self.api_keys.split(",")):
            if not item:
                continue
            tenant, sep, key = item.partition(":")
            if not sep or not tenant or not key:
                raise ValueError("DIRECTOR_API_KEYS entries must look like tenant:key")
            if key in mapping:
                raise ValueError("Duplicate API key configuration")
            mapping[key] = tenant
        return mapping

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.metrics_enabled and (self.metrics_token is None or len(self.metrics_token.get_secret_value()) < 16):
            raise ValueError("Enabled metrics require DIRECTOR_METRICS_TOKEN of at least 16 characters")
        if self.default_duration_seconds > self.max_duration_seconds:
            raise ValueError("default duration must not exceed maximum duration")
        if self.asset_inspection and self.prompt_version != "v2":
            raise ValueError("Asset inspection requires V2 planning")
        if self.tenant_concurrency > self.global_concurrency:
            raise ValueError("Tenant concurrency exceeds global concurrency")
        if self.database_pool_min > self.database_pool_max:
            raise ValueError("Database minimum pool size exceeds maximum")
        if self.storage_backend == "postgres":
            if self.database_url is None or not self.database_url.get_secret_value().startswith(
                ("postgresql://", "postgres://")
            ):
                raise ValueError("Postgres storage requires DIRECTOR_DATABASE_URL with a PostgreSQL DSN")
        _ = self.api_key_map  # validates the format
        if self.env in ("staging", "production"):
            if not self.api_key_map:
                raise ValueError("DIRECTOR_API_KEYS must be set in staging/production")
            if self.llm_provider == "fake":
                raise ValueError("DIRECTOR_LLM_PROVIDER=fake is not allowed in staging/production")
        if self.env == "production":
            if self.storage_backend != "postgres" or not self.admission_enabled:
                raise ValueError("Production requires PostgreSQL and enabled admission control")
            if any(len(key) < 32 for key in self.api_key_map):
                raise ValueError("Production API keys must be at least 32 characters")
            if self.metrics_token and self.metrics_token.get_secret_value() in self.api_key_map:
                raise ValueError("Metrics token must be independent of tenant API keys")
            for origin in self.cors_origin_list:
                parsed = urlsplit(origin)
                if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                        or parsed.path or parsed.query or parsed.fragment or "*" in origin):
                    raise ValueError("Production CORS origins must be explicit HTTPS origins")
            if self.llm_base_url:
                parsed = urlsplit(self.llm_base_url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError("Production custom LLM base URL must use HTTPS without userinfo")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
