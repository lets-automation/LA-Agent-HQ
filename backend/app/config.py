"""Runtime settings from environment / `.env` (repo root or backend/)."""

from __future__ import annotations

import logging
import os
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

    # Which engine runs model calls: api (ANTHROPIC_API_KEY) | claude-cli (Claude Code CLI signed in to your
    # Claude plan) | codex-cli (OpenAI Codex CLI signed in to your ChatGPT plan). See docs/subscription-login.md.
    llm_backend: str = "api"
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
    # Incoming WhatsApp (replies from leads). Generic JSON webhook: POST /api/integrations/whatsapp/inbound with
    # `Authorization: Bearer WHATSAPP_INBOUND_TOKEN`. Meta Cloud API webhook: /api/integrations/whatsapp/meta,
    # verified with WHATSAPP_VERIFY_TOKEN and signed with WHATSAPP_APP_SECRET.
    whatsapp_inbound_token: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    # Send through Meta's WhatsApp Cloud API directly (instead of WHATSAPP_WEBHOOK_URL).
    whatsapp_cloud_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_graph_version: str = "v23.0"
    # Approved template for messages outside WhatsApp's 24-hour window (one {{1}} body variable = the message).
    whatsapp_template_name: str = ""
    whatsapp_template_lang: str = "en"

    # Telegram bot for the Board (alerts, approvals with buttons, chat with the Chief). Create one with @BotFather.
    telegram_bot_token: str = ""
    # Voice notes (Telegram): local speech-to-text with faster-whisper (model downloaded once to FILES_DIR/models).
    # tiny | base | small | medium (small understands Gujarati/Hindi much better than base, but is slower on CPU).
    voice_transcription: bool = True
    voice_model: str = "small"
    # Slack (Socket Mode: no public URL needed). Bot token xoxb-… and app-level token xapp-… (connections:write).
    slack_bot_token: str = ""
    slack_app_token: str = ""
    # Discord bot token (DM the bot to chat; needs the Message Content intent off is fine for DMs).
    discord_bot_token: str = ""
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

    # Subscription CLIs (LLM_BACKEND=claude-cli / codex-cli).
    claude_cli_path: str = "claude"
    codex_cli_path: str = "codex"
    # Codex: models per tier (agents store Claude ids; opus/fable -> chief, sonnet -> worker, haiku -> cheap).
    # Empty = the Codex CLI's default model for your ChatGPT plan.
    codex_model_chief: str = ""
    codex_model_worker: str = ""
    codex_model_cheap: str = ""
    # Self-healing: a failed background run is retried this many times in total, after these waits (minutes).
    run_max_attempts: int = 3
    run_retry_minutes: str = "2,10"
    # Quality checks re-run automatically this long after an agent's setup changes (edits are batched).
    quality_auto_delay_s: int = 60
    # OpenTelemetry tracing (runs, model calls, tool calls). Set the OTLP/HTTP endpoint of your collector to turn it on;
    # OTEL_EXPORTER_OTLP_HEADERS etc. are read by the exporter itself.
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_statement_timeout_ms: int = 60_000  # a single query never runs longer than this (Postgres)
    # "Sign in with Google" for connected apps (Gmail, Calendar, Drive… MCP servers): your own Google Cloud OAuth client
    # (Web application) with the redirect URI  <PUBLIC_URL>/api/mcp/oauth/callback . Guide: docs/apps-skills-quality.md
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    # The address people open the app at (sign-in providers send the browser back here).
    public_url: str = "http://localhost:3000"
    # Key for encrypting stored sign-ins (any long random text). Empty = derived from SESSION_SECRET.
    app_encryption_key: str = ""
    log_level: str = "INFO"  # DEBUG | INFO | WARNING (request URLs are never logged: app/logs.py)
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "la-agent-hq"
    # Model for the helper call that runs web_search / web_fetch on the Claude plan engine.
    web_helper_model: str = "haiku"
    # Parallel CLI calls per process (subscriptions have usage limits; keep this small).
    cli_max_concurrent: int = 2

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
        if self.is_production and "change-me" in (self.database_url + os.environ.get("POSTGRES_PASSWORD", "")):
            raise RuntimeError("POSTGRES_PASSWORD is still the example value from .env.example. Set a real one (and in DATABASE_URL).")
        if not self.session_secret:
            log.warning("SESSION_SECRET not set; using a random value for this process.")
            self.session_secret = secrets.token_urlsafe(48)


# Variables that hold the app's own (the founder's) settings and secrets. A client company's API-key variable and an
# MCP ${VAR} reference may never name one of these (hard rule 1: client companies never use our key or integrations).
EXTRA_PROTECTED_ENV = {"POSTGRES_PASSWORD", "PGPASSWORD", "HQ_DOMAIN", "OTEL_EXPORTER_OTLP_HEADERS", "BACKUP_KEEP_DAYS"}


def is_protected_env(name: str) -> bool:
    n = (name or "").strip().upper()
    return n in {f.upper() for f in Settings.model_fields} or n in EXTRA_PROTECTED_ENV or n.startswith(("POSTGRES_", "OTEL_"))


def env_value(name: str) -> str:
    """A variable from the process environment, else from `.env` (Docker exports .env; local dev doesn't)."""
    if name in os.environ:
        return os.environ[name]
    from dotenv import dotenv_values

    for path in ("../.env", ".env"):
        if Path(path).exists():
            value = dotenv_values(path).get(name)
            if value:
                return value
    return ""


@lru_cache
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()
