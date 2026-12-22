"""Settings from environment variables."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    # repr=False keeps the secrets out of logs and tracebacks.
    anthropic_api_key: str = field(default="", repr=False)
    model: str = "claude-haiku-5-5"
    db_path: Path = Path("data/leads.db")
    sheet_backend: str = "csv"
    csv_path: Path = Path("data/leads.csv")
    google_service_account_file: Path | None = None
    google_sheet_id: str = ""
    google_sheet_tab: str = "Leads"
    telegram_token: str = field(default="", repr=False)
    telegram_chat_id: str = ""
    webhook_secret: str = field(default="", repr=False)
    hot_budget: float = 5000
    retry_delay_seconds: float = 5
    rate_limit_per_minute: int = 20

    @property
    def sheet_url(self) -> str | None:
        if self.sheet_backend != "google":
            return None
        return f"https://docs.google.com/spreadsheets/d/{self.google_sheet_id}"


def load_settings(env: Mapping[str, str]) -> Settings:
    def text(name: str, default: str = "") -> str:
        return env.get(name, "").strip() or default

    def number(name: str, default: float, minimum: float) -> float:
        try:
            value = float(text(name, str(default)))
        except ValueError:
            raise ConfigError(f"{name} must be a number") from None
        if not math.isfinite(value) or value < minimum:
            raise ConfigError(f"{name} must be at least {minimum:g}")
        return value

    account_file = text("GOOGLE_SERVICE_ACCOUNT_FILE")
    settings = Settings(
        anthropic_api_key=text("ANTHROPIC_API_KEY"),
        model=text("CLAUDE_MODEL", Settings.model),
        db_path=Path(text("DB_PATH", str(Settings.db_path))),
        sheet_backend=text("SHEET_BACKEND", Settings.sheet_backend).lower(),
        csv_path=Path(text("CSV_PATH", str(Settings.csv_path))),
        google_service_account_file=Path(account_file) if account_file else None,
        google_sheet_id=text("GOOGLE_SHEET_ID"),
        google_sheet_tab=text("GOOGLE_SHEET_TAB", Settings.google_sheet_tab),
        telegram_token=text("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=text("TELEGRAM_CHAT_ID"),
        webhook_secret=text("WEBHOOK_SECRET"),
        hot_budget=number("HOT_BUDGET", Settings.hot_budget, minimum=0),
        retry_delay_seconds=number("RETRY_DELAY_SECONDS", Settings.retry_delay_seconds, minimum=0),
        rate_limit_per_minute=int(
            number("RATE_LIMIT_PER_MINUTE", Settings.rate_limit_per_minute, minimum=1)
        ),
    )
    _check(settings)
    return settings


def _check(settings: Settings) -> None:
    if settings.sheet_backend not in ("csv", "google"):
        raise ConfigError("SHEET_BACKEND must be csv or google")
    if settings.sheet_backend == "google":
        file = settings.google_service_account_file
        if file is None or not settings.google_sheet_id:
            raise ConfigError(
                "SHEET_BACKEND=google needs GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SHEET_ID"
            )
        if not file.is_file():
            raise ConfigError(f"GOOGLE_SERVICE_ACCOUNT_FILE: {file} does not exist")
    if bool(settings.telegram_token) != bool(settings.telegram_chat_id):
        raise ConfigError("Set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or neither")
