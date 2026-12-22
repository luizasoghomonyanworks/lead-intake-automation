"""Telegram cards for the sales team, sent through the Bot API."""

from __future__ import annotations

import html
from typing import Protocol

import httpx

from .errors import StepError, parse_retry_after
from .models import Extraction, Lead, Priority
from .rules import clean_text
from .sheets import format_budget

API_URL = "https://api.telegram.org"
MAX_RAW_CHARS = 1000  # Telegram accepts at most 4096 characters per message
ICONS = {Priority.HOT: "🔥", Priority.WARM: "🟢", Priority.COLD: "🔵"}


class Notifier(Protocol):
    async def send(self, text: str) -> None:
        """Raises StepError."""
        ...


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, client: httpx.AsyncClient | None = None) -> None:
        self._url = f"{API_URL}/bot{token}/sendMessage"  # contains the token: never print it
        self._chat_id = chat_id
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def send(self, text: str) -> None:
        payload = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        try:
            response = await self._client.post(self._url, json=payload)
        except httpx.HTTPError as error:
            raise StepError(f"Telegram: {type(error).__name__}", temporary=True) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if data.get("ok"):
            return
        code = response.status_code
        raise StepError(
            f"Telegram: HTTP {code}: {data.get('description', 'no description')}",
            temporary=code == 429 or code >= 500,
            retry_after=parse_retry_after(data.get("parameters", {}).get("retry_after")),
        )


class ConsoleNotifier:
    """Prints the cards instead of sending them (--dry-run)."""

    async def send(self, text: str) -> None:
        print(f"\n--- notification ---\n{text}\n")


def format_card(
    lead: Lead, extraction: Extraction, priority: Priority, sheet_url: str | None
) -> str:
    contact = [extraction.contact_name, extraction.company, extraction.email, extraction.phone]
    deadline = extraction.deadline or ""
    if extraction.deadline_text:
        wording = f"“{extraction.deadline_text}”"
        deadline = f"{deadline} ({wording})" if deadline else wording
    lines = [
        f"{ICONS[priority]} <b>{priority.value.upper()}</b> · {extraction.service.value}",
        _escape(extraction.summary),
        "",
        _line("Contact", ", ".join(part for part in contact if part) or "not given"),
        _line("Budget", format_budget(extraction)),
        _line("Deadline", deadline),
        _line("Details", extraction.details),
        _line("Ask", "; ".join(extraction.missing_info)),
    ]
    return _finish(lines, lead, sheet_url)


def format_review_card(lead: Lead, sheet_url: str | None) -> str:
    contact = [clean_text(lead.name, 200), clean_text(lead.email, 254)]
    lines = [
        "⚠️ <b>NEEDS REVIEW</b> · could not be read automatically",
        _line("Contact", ", ".join(part for part in contact if part)),
        "",
        _escape(clean_text(lead.message, MAX_RAW_CHARS) or ""),
    ]
    return _finish(lines, lead, sheet_url)


def _finish(lines: list[str | None], lead: Lead, sheet_url: str | None) -> str:
    footer = f"<code>{lead.id}</code>"
    if sheet_url:
        footer += f' · <a href="{html.escape(sheet_url)}">Open table</a>'
    return "\n".join(line for line in [*lines, "", footer] if line is not None)


def _line(label: str, value: str | None) -> str | None:
    return f"<b>{label}:</b> {_escape(value)}" if value else None


def _escape(text: str) -> str:
    # Everything in a card comes from a stranger or from the model.
    return html.escape(text, quote=False)
