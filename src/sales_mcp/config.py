"""
config.py — Environment variable loading and validation for the Sales MCP Server.

Loads all required configuration from a .env file (or real environment variables)
using pydantic-settings. Fails fast at startup if any required variable is missing,
printing a clear message indicating which variable is absent.
"""

import logging
import sys
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """All configuration for the Sales MCP Server.

    Variables are loaded from the environment or a .env file.
    Any missing required variable causes an immediate startup failure.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Salesforce ─────────────────────────────────────────────────────────────
    sf_instance_url: str
    sf_client_id: str
    sf_private_key_path: str
    sf_username: str

    # ── SendGrid ───────────────────────────────────────────────────────────────
    sendgrid_api_key: str
    sendgrid_from_email: str

    # ── Twilio ─────────────────────────────────────────────────────────────────
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_whatsapp_from: str
    twilio_voice_from: str

    # ── Retell AI ──────────────────────────────────────────────────────────────
    retell_api_key: str
    retell_agent_id: str

    # ── Google Calendar ────────────────────────────────────────────────────────
    gcal_service_account_path: str
    gcal_calendar_id: str
    gcal_sales_rep_email: str

    # ── Server ─────────────────────────────────────────────────────────────────
    mcp_transport: Literal["stdio", "sse"] = "stdio"
    webhook_base_url: str = ""
    log_level: str = "INFO"

    # ── Optional / derived ─────────────────────────────────────────────────────
    sf_api_version: str = "v58.0"
    http_timeout_seconds: int = 10

    @field_validator("sf_private_key_path")
    @classmethod
    def private_key_must_exist(cls, v: str) -> str:
        path = Path(v)
        if not path.exists():
            raise ValueError(
                f"SF_PRIVATE_KEY_PATH points to a file that does not exist: {v!r}"
            )
        return v

    @field_validator("gcal_service_account_path")
    @classmethod
    def gcal_sa_must_exist(cls, v: str) -> str:
        path = Path(v)
        if not path.exists():
            raise ValueError(
                f"GCAL_SERVICE_ACCOUNT_PATH points to a file that does not exist: {v!r}"
            )
        return v

    @field_validator("log_level")
    @classmethod
    def normalise_log_level(cls, v: str) -> str:
        upper = v.upper()
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if upper not in valid:
            raise ValueError(f"LOG_LEVEL must be one of {valid}, got {v!r}")
        return upper

    @model_validator(mode="after")
    def warn_sse_without_webhook(self) -> "Settings":
        if self.mcp_transport == "sse" and not self.webhook_base_url:
            logger.warning(
                "MCP_TRANSPORT=sse but WEBHOOK_BASE_URL is not set. "
                "Retell AI call-completed webhooks will not work correctly."
            )
        return self

    @property
    def sf_base_url(self) -> str:
        """Salesforce REST API base URL."""
        return f"{self.sf_instance_url}/services/data/{self.sf_api_version}"

    @property
    def call_completed_webhook_url(self) -> str:
        """Full URL for the Retell AI call-completed webhook."""
        return f"{self.webhook_base_url}/webhooks/call-completed"


def load_config() -> Settings:
    """Load and validate settings, exiting with a helpful message on failure."""
    try:
        settings = Settings()  # type: ignore[call-arg]
        logging.basicConfig(level=settings.log_level)
        logger.info("Configuration loaded successfully (transport=%s)", settings.mcp_transport)
        return settings
    except Exception as exc:  # noqa: BLE001
        # pydantic-settings produces clear messages for missing fields
        print(f"\n[sales-mcp] CONFIGURATION ERROR — cannot start server:\n{exc}\n", file=sys.stderr)
        sys.exit(1)


# Module-level singleton — import `config` everywhere else
config: Settings = load_config()
