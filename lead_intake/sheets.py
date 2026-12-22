"""The table of leads: a CSV file or a Google Sheet."""

from __future__ import annotations

import asyncio
import csv
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import gspread
import requests
from google.auth.exceptions import GoogleAuthError, TransportError
from gspread.utils import InsertDataOption, ValueInputOption

from .errors import StepError
from .models import Extraction, Lead, Priority
from .rules import clean_text

COLUMNS = [
    "received_at",
    "lead_id",
    "priority",
    "service",
    "summary",
    "contact_name",
    "company",
    "email",
    "phone",
    "budget",
    "deadline",
    "urgency",
    "language",
    "missing_info",
    "source",
    "raw_message",
]
NEEDS_REVIEW = "NEEDS REVIEW"
MAX_RAW_CHARS = 1000

Row = dict[str, str]


class SheetWriter(Protocol):
    async def append(self, row: Row) -> str:
        """Adds the row unless its lead_id is already there. Returns a reference to the row.

        Raises StepError. The check matters when a write succeeded but its confirmation was lost,
        because of a timeout or a crash.
        """
        ...


def build_row(lead: Lead, extraction: Extraction, priority: Priority) -> Row:
    return _base_row(lead) | {
        "priority": priority.value,
        "service": extraction.service.value,
        "summary": extraction.summary,
        "contact_name": extraction.contact_name or "",
        "company": extraction.company or "",
        "email": extraction.email or "",
        "phone": extraction.phone or "",
        "budget": format_budget(extraction),
        "deadline": extraction.deadline or extraction.deadline_text or "",
        "urgency": extraction.urgency.value,
        "language": extraction.language or "",
        "missing_info": "; ".join(extraction.missing_info),
    }


def build_review_row(lead: Lead) -> Row:
    return _base_row(lead) | {
        "priority": NEEDS_REVIEW,
        "contact_name": clean_text(lead.name, 200) or "",
        "email": clean_text(lead.email, 254) or "",
    }


def _base_row(lead: Lead) -> Row:
    return dict.fromkeys(COLUMNS, "") | {
        "received_at": lead.received_at.isoformat(timespec="seconds"),
        "lead_id": lead.id,
        "source": lead.source,
        "raw_message": lead.message[:MAX_RAW_CHARS],
    }


def format_budget(extraction: Extraction) -> str:
    low, high = extraction.budget_min, extraction.budget_max
    if low is None and high is None:
        return ""
    if low is None:
        text = f"up to {_amount(high)}"
    elif high is None:
        text = f"from {_amount(low)}"
    elif low == high:
        text = _amount(low)
    else:
        text = f"{_amount(low)}-{_amount(high)}"
    return f"{text} {extraction.budget_currency or ''}".strip()


def _amount(value: float | None) -> str:
    return f"{value:.2f}".removesuffix(".00")


class CsvSheetWriter:
    def __init__(self, path: Path) -> None:
        self._path = path

    async def append(self, row: Row) -> str:
        try:
            return await asyncio.to_thread(self._append, row)
        except OSError as error:
            raise StepError(f"CSV file: {type(error).__name__}", temporary=True) from error

    def _append(self, row: Row) -> str:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        rows = self._read()
        if rows and rows[0] != COLUMNS:
            raise StepError("CSV file: the first row is not the expected header")
        ids = [existing[1] for existing in rows if len(existing) > 1]
        if row["lead_id"] in ids:
            return self._ref(ids.index(row["lead_id"]) + 1)

        # The utf-8 signature makes Excel show non-English text correctly.
        with self._path.open("a", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            if not rows:
                writer.writerow(COLUMNS)
                rows = [COLUMNS]
            writer.writerow([escape_formula(row[column]) for column in COLUMNS])
        return self._ref(len(rows) + 1)

    def _read(self) -> list[list[str]]:
        if not self._path.exists():
            return []
        with self._path.open(encoding="utf-8-sig", newline="") as file:
            return list(csv.reader(file))

    def _ref(self, number: int) -> str:
        return f"{self._path.name} row {number}"


def escape_formula(value: str) -> str:
    """Excel and Google Sheets run a CSV cell that starts like a formula, even one from a form."""
    return f"'{value}" if value.lstrip().startswith(("=", "+", "-", "@")) else value


class GoogleSheetWriter:
    """Writes in RAW mode: Google Sheets stores the values as text and never runs them."""

    def __init__(self, open_worksheet: Callable[[], gspread.Worksheet]) -> None:
        self._open_worksheet = open_worksheet
        self._worksheet: gspread.Worksheet | None = None

    async def append(self, row: Row) -> str:
        try:
            return await asyncio.to_thread(self._append, row)
        except gspread.exceptions.APIError as error:
            code = error.response.status_code
            temporary = code in (408, 429) or code >= 500
            raise StepError(f"Google Sheets: HTTP {code}", temporary=temporary) from error
        except (requests.RequestException, TransportError) as error:
            raise StepError(f"Google Sheets: {type(error).__name__}", temporary=True) from error
        except gspread.WorksheetNotFound as error:
            raise StepError("Google Sheets: there is no tab with this name") from error
        except PermissionError as error:
            raise StepError("Google Sheets: share the sheet with the service account") from error
        except (gspread.exceptions.GSpreadException, GoogleAuthError, ValueError) as error:
            raise StepError(f"Google Sheets: {type(error).__name__}") from error

    def _append(self, row: Row) -> str:
        worksheet = self._ready_worksheet()
        ids = worksheet.col_values(COLUMNS.index("lead_id") + 1)
        if row["lead_id"] in ids:
            return f"{worksheet.title} row {ids.index(row['lead_id']) + 1}"
        response = worksheet.append_row(
            [row[column] for column in COLUMNS],
            value_input_option=ValueInputOption.raw,
            insert_data_option=InsertDataOption.insert_rows,
            table_range="A1",
        )
        return response["updates"]["updatedRange"]

    def _ready_worksheet(self) -> gspread.Worksheet:
        if self._worksheet is None:
            worksheet = self._open_worksheet()
            header = worksheet.row_values(1)
            if not header:
                worksheet.update([COLUMNS], "A1", value_input_option=ValueInputOption.raw)
            elif header != COLUMNS:
                raise StepError("Google Sheets: the first row is not the expected header")
            self._worksheet = worksheet  # remembered only after the header is known to be right
        return self._worksheet


def open_google_worksheet(account_file: Path, sheet_id: str, tab: str) -> gspread.Worksheet:
    client = gspread.service_account(filename=account_file)
    client.set_timeout(30)
    return client.open_by_key(sheet_id).worksheet(tab)
