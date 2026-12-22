"""Data that travels through the service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

MAX_MESSAGE_CHARS = 5000


class Status(StrEnum):
    RECEIVED = "received"
    PROCESSING = "processing"
    DONE = "done"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class Service(StrEnum):
    WEBSITE = "website"
    ONLINE_STORE = "online_store"
    REDESIGN = "redesign"
    BRANDING = "branding"
    SEO = "seo"
    MAINTENANCE = "maintenance"
    OTHER = "other"


class Urgency(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Priority(StrEnum):
    HOT = "hot"
    WARM = "warm"
    COLD = "cold"
    SPAM = "spam"


class LeadIn(BaseModel):
    """What the form, the webhook and the example files send."""

    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    name: str | None = Field(default=None, max_length=200)
    # Not checked here: a typo in the address must not reject the inquiry.
    email: str | None = Field(default=None, max_length=254)
    source: str | None = Field(default=None, max_length=50)


class Extraction(BaseModel):
    """The structured part of a lead. Types are checked here, contents in rules.py."""

    model_config = ConfigDict(allow_inf_nan=False)

    contact_name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    service: Service
    summary: str = Field(min_length=1)
    details: str | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    budget_currency: str | None = None
    deadline: str | None = None
    deadline_text: str | None = None
    urgency: Urgency
    language: str | None = None
    missing_info: list[str] = Field(default_factory=list)
    is_spam: bool


@dataclass(frozen=True)
class Lead:
    """One row of the `leads` table."""

    id: str
    received_at: datetime
    source: str
    name: str | None
    email: str | None
    message: str
    status: Status = Status.RECEIVED
    attempts: int = 0
    last_error: str | None = None
    extraction: Extraction | None = None
    sheet_row_ref: str | None = None
    notified_at: str | None = None
    processed_at: str | None = None
