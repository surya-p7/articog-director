"""Application settings. Everything configurable comes from DIRECTOR_* environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DIRECTOR_", env_file=".env", extra="ignore", populate_by_name=True
    )

    env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    log_json: bool = True
    cors_origins: str = ""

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
    llm_timeout_s: float = 90.0
    llm_max_retries: int = 2  # transport-level retries inside the provider SDK
    llm_max_attempts: int = 3  # output-repair attempts (invalid JSON / failed validation)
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
    prompt_version: str = "v1"
    default_duration_seconds: int = 15
    max_duration_seconds: int = 120
    max_shots: int = 12

    storage_backend: Literal["memory"] = "memory"

    # Articog gateway (dispatch comes in the next phase)
    gateway_base_url: str | None = None
    gateway_api_key: SecretStr | None = None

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
            mapping[key] = tenant
        return mapping

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        _ = self.api_key_map  # validates the format
        if self.env in ("staging", "production"):
            if not self.api_key_map:
                raise ValueError("DIRECTOR_API_KEYS must be set in staging/production")
            if self.llm_provider == "fake":
                raise ValueError("DIRECTOR_LLM_PROVIDER=fake is not allowed in staging/production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
