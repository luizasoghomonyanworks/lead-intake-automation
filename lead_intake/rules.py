"""Deterministic rules: clean-up of the extracted fields and the priority. No model involved."""

from __future__ import annotations

import re
from datetime import date, timedelta

from .models import Extraction, Lead, Priority, Urgency

EMAIL = re.compile(r"[^@\s<>]+@[^@\s<>.]+(\.[^@\s<>.]+)+")
MIN_PHONE_DIGITS = 7
# No real number is longer, and an unlimited one could push a Telegram card over its size limit.
MAX_PHONE_DIGITS = 20
# The threshold is compared without conversion, so it only makes sense for similar currencies.
HOT_CURRENCIES = {"USD", "EUR", "GBP"}


def normalize(raw: Extraction, lead: Lead) -> Extraction:
    """What the person typed into the form fields wins over what the model found in the text."""
    email = clean_email(lead.email) or clean_email(raw.email)
    missing = [text for item in raw.missing_info[:10] if (text := clean_text(item, 150))]
    if email is None and (typed := clean_text(lead.email or raw.email, 100)):
        # The manager can often see the typo, so the text is not thrown away. This note replaces
        # the model's own wording of the same request and goes first: without it nobody can reply.
        missing = [item for item in missing if "email" not in item.lower()]
        missing.insert(0, f"a valid email address (got: {typed})")
    budget_min, budget_max = clean_budget(raw.budget_min, raw.budget_max)
    return Extraction(
        contact_name=clean_text(lead.name, 200) or clean_text(raw.contact_name, 200),
        company=clean_text(raw.company, 200),
        email=email,
        phone=clean_phone(raw.phone),
        service=raw.service,
        summary=clean_text(raw.summary, 200) or "(no summary)",
        details=clean_text(raw.details, 400),
        budget_min=budget_min,
        budget_max=budget_max,
        budget_currency=clean_code(raw.budget_currency, r"[A-Z]{3}"),
        deadline=clean_deadline(raw.deadline, lead.received_at.date()),
        deadline_text=clean_text(raw.deadline_text, 100),
        urgency=raw.urgency,
        language=clean_code(raw.language, r"[a-z]{2}"),
        missing_info=missing,
        is_spam=raw.is_spam,
    )


def decide_priority(extraction: Extraction, hot_budget: float) -> Priority:
    if extraction.is_spam:
        return Priority.SPAM
    big_budget = (
        extraction.budget_max is not None
        and extraction.budget_max >= hot_budget
        and extraction.budget_currency in HOT_CURRENCIES
    )
    if extraction.urgency is Urgency.HIGH or big_budget:
        return Priority.HOT
    if not extraction.email and not extraction.phone:
        return Priority.COLD
    return Priority.WARM


def clean_text(value: str | None, limit: int) -> str | None:
    text = " ".join((value or "").split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or None


def clean_email(value: str | None) -> str | None:
    text = (value or "").strip()
    return text if len(text) <= 254 and EMAIL.fullmatch(text) else None


def clean_phone(value: str | None) -> str | None:
    text = (value or "").strip()
    digits = re.sub(r"[^0-9]", "", text)
    if not MIN_PHONE_DIGITS <= len(digits) <= MAX_PHONE_DIGITS:
        return None
    return f"+{digits}" if text.startswith("+") else digits


def clean_budget(low: float | None, high: float | None) -> tuple[float | None, float | None]:
    low, high = (None if value is None or value < 0 else value for value in (low, high))
    if low is not None and high is not None and low > high:
        low, high = high, low
    return low, high


def clean_code(value: str | None, pattern: str) -> str | None:
    text = (value or "").strip()
    return text if re.fullmatch(pattern, text) else None


def clean_deadline(value: str | None, received: date) -> str | None:
    try:
        deadline = date.fromisoformat((value or "").strip())
    except ValueError:
        return None
    # One day of tolerance: the customer's "today" can still be yesterday in UTC.
    return deadline.isoformat() if deadline >= received - timedelta(days=1) else None
