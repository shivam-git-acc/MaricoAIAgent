"""Application configuration.

All settings come from the environment (``backend/.env`` locally). Secrets are read
here and nowhere else outside the provider adapter that needs them; nothing in this
module is ever serialised to an API response.
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://shivam:marico_local@localhost:5432/marico_sales"
    test_database_url: str = (
        "postgresql+psycopg://shivam:marico_local@localhost:5432/marico_sales_test"
    )

    # The synthetic workbook's internal "today". See .env.example for why this exists.
    data_as_of_date: _dt.date = _dt.date(2026, 11, 20)

    llm_provider: str = "mock"
    llm_model: str = "gemini-2.5-flash"
    # Tried in order when the model before is overloaded or out of quota for the
    # minute. A 503 is one model's capacity, so another Gemini answers the turn
    # instead of the deterministic agent, whose voice is noticeably different.
    llm_fallback_models: str = "gemini-3.5-flash,gemini-3.6-flash"
    gemini_api_key: str = ""
    max_tool_iterations: int = 6

    mcp_transport: str = "stdio"
    mcp_server_command: str = "python -m app.infrastructure.mcp.server"

    voice_mode: str = "browser"

    cors_origins: str = "http://localhost:5173"

    # Inventory snapshots older than this (relative to data_as_of_date) are treated as
    # stale: the agent must say availability cannot be confirmed rather than guess.
    stock_snapshot_max_age_days: int = 7

    recommendation_weights_path: Path = Field(
        default=BACKEND_ROOT / "app" / "config" / "recommendation_weights.yaml"
    )
    workbook_path: Path = Field(default=PROJECT_ROOT / "Marico_Synthetic_Data.xlsx")

    @field_validator("llm_provider", "voice_mode", mode="before")
    @classmethod
    def _lower(cls, v: object) -> object:
        return v.lower().strip() if isinstance(v, str) else v

    @property
    def llm_model_chain(self) -> tuple[str, ...]:
        """Every model the agent may use, primary first, without duplicates."""
        chain = [self.llm_model.strip()]
        for name in self.llm_fallback_models.split(","):
            if (cleaned := name.strip()) and cleaned not in chain:
                chain.append(cleaned)
        return tuple(chain)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def async_database_url(self) -> str:
        return self.database_url

    def redacted(self) -> dict[str, object]:
        """Settings safe to expose in diagnostics: no URLs with credentials, no keys."""
        return {
            "app_env": self.app_env,
            "agent_provider": self.llm_provider,
            "llm_model": self.llm_model if self.llm_provider != "mock" else None,
            "llm_model_chain": (
                ", ".join(self.llm_model_chain) if self.llm_provider != "mock" else None
            ),
            "llm_key_configured": bool(self.gemini_api_key),
            "data_as_of_date": self.data_as_of_date.isoformat(),
            "voice_mode": self.voice_mode,
            "max_tool_iterations": self.max_tool_iterations,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
