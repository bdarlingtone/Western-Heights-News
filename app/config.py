"""Application settings.

Every value is read from environment variables (see ``.env.example``).
Secrets are never hard-coded; missing integrations are reported as
"unconfigured" instead of being simulated.
"""
from __future__ import annotations

import secrets
import shlex
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
INSTANCE_DIR = BASE_DIR / "instance"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- application -------------------------------------------------------
    app_env: str = "development"
    app_name: str = "Western Heights News"
    public_base_url: str = "http://localhost:8000"
    site_timezone: str = "Africa/Blantyre"
    secret_key: str = ""
    cookie_secure: bool = False
    database_url: str = ""
    log_level: str = "INFO"

    # --- bootstrap admin ---------------------------------------------------
    admin_name: str = "Darlingtone Bemah"
    admin_email: str = "bdarlingtone@gmail.com"
    admin_password: str = ""

    # --- audience defaults -------------------------------------------------
    default_recipient_name: str = "Darlingtone Bemah"
    default_email_recipient: str = "bdarlingtone@gmail.com"
    default_whatsapp_recipient: str = "265994455265"

    # --- AI ----------------------------------------------------------------
    ai_provider: str = "none"
    ai_model: str = "gpt-4.1-mini"
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_max_tokens: int = 900
    ai_timeout_seconds: int = 45

    # --- email -------------------------------------------------------------
    email_provider: str = "none"
    email_from_name: str = "Western Heights News"
    email_from_address: str = ""
    email_admin_recipient: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    sendgrid_api_key: str = ""

    # --- whatsapp ----------------------------------------------------------
    whatsapp_provider: str = "none"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_api_version: str = "v23.0"
    whatsapp_template_name: str = ""
    whatsapp_template_language: str = "en"
    whatsapp_opt_in_confirmed: bool = False
    # Override only for the official Graph host or an authorised test proxy.
    whatsapp_graph_base_url: str = "https://graph.facebook.com"

    # --- operations --------------------------------------------------------
    enable_scheduler: bool = True
    health_token: str = ""
    trusted_proxies: str = ""
    retention_days: int = 180

    # ----------------------------------------------------------------------
    @field_validator("public_base_url")
    @classmethod
    def _strip_base_url(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.site_timezone)

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{INSTANCE_DIR / 'whn.db'}"

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}

    @property
    def effective_secret_key(self) -> str:
        """Return the configured secret, or a per-boot ephemeral one.

        An ephemeral key keeps local development convenient but invalidates
        sessions on restart, which is the safe behaviour when the operator
        forgot to configure a persistent secret.
        """
        if self.secret_key:
            return self.secret_key
        if not hasattr(self, "_ephemeral_secret"):
            object.__setattr__(self, "_ephemeral_secret", secrets.token_urlsafe(64))
        return self._ephemeral_secret  # type: ignore[attr-defined]

    @property
    def proxy_list(self) -> list[str]:
        try:
            return shlex.split(self.trusted_proxies)
        except ValueError:
            return []


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
