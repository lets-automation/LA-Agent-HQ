"""Runtime settings from environment / `.env` (repo root or backend/)."""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    """All configuration. See `.env.example` for documentation of each key."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_version: str = "dev"  # set by the Docker build (git commit)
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
    # Runaway guard: an agent can't be queued more than this many (non-chat) runs per hour.
    max_runs_per_hour: int = 30

    # inline = agent runs execute as asyncio tasks in the API process (dev, tests);
    # worker = runs go to the arq worker via Redis (docker compose sets this).
    run_mode: str = "inline"
    # Inline mode only: tick heartbeats inside the API process (tests switch it off).
    scheduler_enabled: bool = True

    # Optional webhook (Zapier/Make/your own) that publishes approved LinkedIn posts. Empty = post manually.
    linkedin_webhook_url: str = ""
    # Your existing WhatsApp agent/API: approved messages are POSTed as {"to", "message", "lead_id"} with a Bearer token.
    whatsapp_webhook_url: str = ""
    whatsapp_webhook_token: str = ""
    # SMTP for approved emails.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True

    # Claude Code bridge: a routine with an API trigger on YOUR claude.ai account (docs/claude-code-bridge.md).
    routine_fire_url: str = ""
    routine_fire_token: str = ""

    # Letterhead on exported proposals.
    company_tagline: str = "AI & automation for Gujarat businesses"
    company_address: str = "Surat, Gujarat"
    company_phone: str = ""
    company_email: str = ""
    company_website: str = ""

    company_name: str = "Lets Automation"
    timezone: str = "Asia/Kolkata"

    # Where uploaded files and generated deliverables live (a Docker volume in compose).
    files_dir: str = "../data/files"
    max_upload_mb: int = 20
    # Repo `config/` folder (pricing.yaml, company_template.yaml). Docker copies it to /app/config.
    config_dir: str = ""

    # Knowledge-base embeddings: e5 (local multilingual model, downloaded once) | hash (offline, lexical only)
    embeddings: str = "e5"

    # Thinking depth for agent calls: low | medium | high | xhigh | max
    llm_effort: str = "medium"
    llm_max_tokens: int = 32000

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def config_path(self) -> Path:
        """Directory holding pricing.yaml / company_template.yaml."""
        if self.config_dir:
            return Path(self.config_dir)
        here = Path(__file__).resolve()
        for parent in here.parents:  # repo root (dev) or /app (Docker)
            if (parent / "config" / "pricing.yaml").exists():
                return parent / "config"
        return here.parents[2] / "config"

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
