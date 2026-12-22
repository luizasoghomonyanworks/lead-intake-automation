"""What happens to one lead: extract, validate, set priority, write to the table, notify.

Every finished step is recorded in the database before the next one starts, so a lead can be
processed again after a crash without repeating what is already done.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from .errors import StepError
from .extraction import Extractor
from .models import Extraction, Lead, Priority, Status
from .notifier import Notifier, format_card, format_review_card
from .rules import decide_priority, normalize
from .sheets import SheetWriter, build_review_row, build_row
from .storage import Storage

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MAX_RETRY_AFTER = 60  # one worker: a longer pause would hold up all other leads

T = TypeVar("T")


class Pipeline:
    def __init__(
        self,
        storage: Storage,
        extractor: Extractor,
        sheet: SheetWriter,
        notifier: Notifier | None,
        *,
        hot_budget: float,
        retry_delay: float,
        sheet_url: str | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._storage = storage
        self._extractor = extractor
        self._sheet = sheet
        self._notifier = notifier
        self._hot_budget = hot_budget
        self._retry_delay = retry_delay
        self._sheet_url = sheet_url
        self._sleep = sleep

    async def process(self, lead_id: str) -> Status:
        try:
            status = await self._run_steps(lead_id)
        except StepError:
            status = Status.FAILED  # the retry loop has recorded the reason
        except Exception as error:  # a bug must not stop the worker
            log.exception("Lead %s: unexpected error", lead_id)
            reason = f"unexpected {type(error).__name__}"
            await asyncio.to_thread(self._storage.record_error, lead_id, reason)
            status = Status.FAILED
        await asyncio.to_thread(self._storage.finish, lead_id, status)
        log.info("Lead %s: %s", lead_id, status)
        return status

    async def _run_steps(self, lead_id: str) -> Status:
        await asyncio.to_thread(self._storage.start, lead_id)
        lead = await asyncio.to_thread(self._storage.get, lead_id)
        if lead is None:
            raise LookupError(lead_id)

        extraction = await self._extract(lead)
        if extraction is None:  # a person has to read this one
            priority = None
            row = build_review_row(lead)
            card = format_review_card(lead, self._sheet_url)
        else:
            priority = decide_priority(extraction, self._hot_budget)
            row = build_row(lead, extraction, priority)
            card = None
            if priority is not Priority.SPAM:
                card = format_card(lead, extraction, priority, self._sheet_url)

        if lead.sheet_row_ref is None:
            row_ref = await self._retry(lead.id, "table", lambda: self._sheet.append(row))
            await asyncio.to_thread(self._storage.save_row_ref, lead.id, row_ref)
        if lead.notified_at is None and card is not None:
            await self._notify(lead.id, card)
        return Status.NEEDS_REVIEW if extraction is None else Status.DONE

    async def _extract(self, lead: Lead) -> Extraction | None:
        if lead.extraction is not None:
            return lead.extraction
        if lead.sheet_row_ref is not None:
            return None  # an earlier run already wrote this lead down as NEEDS REVIEW
        try:
            raw = await self._retry(lead.id, "extract", lambda: self._extractor.extract(lead))
        except StepError:
            return None
        extraction = normalize(raw, lead)
        await asyncio.to_thread(self._storage.save_extraction, lead.id, extraction)
        return extraction

    async def _notify(self, lead_id: str, card: str) -> None:
        if self._notifier is None:
            log.info("Lead %s: Telegram is not configured, no notification", lead_id)
            return
        notifier = self._notifier
        await self._retry(lead_id, "notify", lambda: notifier.send(card))
        await asyncio.to_thread(self._storage.mark_notified, lead_id)

    async def _retry(self, lead_id: str, step: str, call: Callable[[], Awaitable[T]]) -> T:
        """Repeats temporary errors with growing pauses; other errors are raised at once."""
        attempt = 1
        while True:
            try:
                return await call()
            except StepError as error:
                log.warning("Lead %s: %s, attempt %d: %s", lead_id, step, attempt, error)
                await asyncio.to_thread(self._storage.record_error, lead_id, f"{step}: {error}")
                can_wait = error.temporary and error.retry_after <= MAX_RETRY_AFTER
                if not can_wait or attempt == MAX_ATTEMPTS:
                    raise
                await self._sleep(max(self._retry_delay * 2 ** (attempt - 1), error.retry_after))
                attempt += 1
