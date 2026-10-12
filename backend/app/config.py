"""Runtime settings from environment / `.env` (repo root or backend/)."""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    """All configuration. See `.env.example` for documentation of each key."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    session_secret: str = ""
    database_url: str = "postgresql+asyncpg://hq:hq@localhost:5432/hq"
    redis_url: str = "redis://localhost:6379/0"
    allowed_origins: str = "http://localhost:3000"
    max_users: int = 4
    session_days: int = 14

    anthropic_api_key: str = ""
    model_chief: str = "claude-opus-5-5"
    model_worker: str = "claude-sonnet-5-5"
    model_cheap: str = "claude-haiku-5-5"
    monthly_budget_usd: float = 90.0

    auto_approve_hires: bool = False
    max_agents: int = 15
    max_tool_steps: int = 25
    max_hierarchy_depth: int = 3
    max_run_minutes: int = 10

    company_name: str = "Lets Automation"

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def origins(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}

    def require_secrets(self) -> None:
        """Fail fast in production if security-critical settings are missing."""
        if self.is_production and len(self.session_secret) < 32:
            raise RuntimeError("SESSION_SECRET must be set (32+ random chars) in production.")
        if not self.session_secret:
            log.warning("SESSION_SECRET not set; using a random value for this process.")
            self.session_secret = secrets.token_urlsafe(48)


@lru_cache
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()
