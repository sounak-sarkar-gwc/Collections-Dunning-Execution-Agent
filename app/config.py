"""
Central configuration for the AG-006 Collections & Dunning Execution agent.
Loaded once from environment variables / .env, validated eagerly so a
misconfigured deployment fails fast at startup.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent


class ConfigError(Exception):
    """Raised when the loaded configuration is internally inconsistent."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- Groq / LLM narration (never used for dunning-stage/risk decisions) ----
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="llama-3.1-8b-instant", alias="GROQ_MODEL")
    groq_timeout_seconds: float = Field(default=12.0, alias="GROQ_TIMEOUT_SECONDS")

    # ---- Day-count thresholds (business rule) ----
    stage1_max_days: int = Field(default=10, alias="AG006_STAGE1_MAX_DAYS")
    stage2_max_days: int = Field(default=30, alias="AG006_STAGE2_MAX_DAYS")
    stage3_max_days: int = Field(default=60, alias="AG006_STAGE3_MAX_DAYS")

    ar_aging_csv: str = Field(default="app/data/ar_aging_raw.csv", alias="AG006_AR_AGING_CSV")

    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8006, alias="API_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    cors_origins: str = Field(default="*", alias="CORS_ORIGINS")

    @model_validator(mode="after")
    def _validate_business_rules(self) -> "Settings":
        if not (0 < self.stage1_max_days < self.stage2_max_days < self.stage3_max_days):
            raise ConfigError(
                "Invalid thresholds: require "
                "0 < AG006_STAGE1_MAX_DAYS < AG006_STAGE2_MAX_DAYS < AG006_STAGE3_MAX_DAYS "
                f"(got {self.stage1_max_days}, {self.stage2_max_days}, {self.stage3_max_days})"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def resolve_path(self, raw: str) -> Path:
        p = Path(raw)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    @property
    def groq_enabled(self) -> bool:
        return bool(self.groq_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
