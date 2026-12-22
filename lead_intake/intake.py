"""Accepts leads and processes them in the background, one at a time. Knows nothing about HTTP."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from .models import Lead, LeadIn, Status
from .pipeline import Pipeline
from .storage import Storage, make_dedup_key

log = logging.getLogger(__name__)


class IntakeService:
    def __init__(self, storage: Storage, pipeline: Pipeline) -> None:
        self._storage = storage
        self._pipeline = pipeline
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Queues the leads that a crash or a restart left unfinished, then starts the worker."""
        unfinished = await asyncio.to_thread(
            self._storage.ids_with_status, Status.RECEIVED, Status.PROCESSING
        )
        for lead_id in unfinished:
            self._queue.put_nowait(lead_id)
        if unfinished:
            log.info("Resuming %d unfinished leads", len(unfinished))
        self._worker = asyncio.create_task(self._work())

    async def stop(self) -> None:
        """An interrupted lead keeps the status `processing` and is resumed at the next start."""
        if self._worker:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker

    async def submit(
        self, data: LeadIn, channel: str, idempotency_key: str | None = None
    ) -> tuple[Lead, bool]:
        """Saves the lead first and queues it second, so an accepted lead is never only in memory.

        Returns the lead and whether it is new.
        """
        key = make_dedup_key(data, channel, idempotency_key)
        source = data.source or channel
        lead, is_new = await asyncio.to_thread(self._storage.add, data, source, key)
        if is_new:
            self._queue.put_nowait(lead.id)
            log.info("Lead %s: received", lead.id)
        else:
            log.info("Lead %s: repeated request ignored", lead.id)
        return lead, is_new

    async def status(self, lead_id: str) -> Status | None:
        lead = await asyncio.to_thread(self._storage.get, lead_id)
        return lead.status if lead else None

    async def check(self) -> None:
        """Raises sqlite3.Error if the database does not work."""
        await asyncio.to_thread(self._storage.ping)

    async def idle(self) -> None:
        """Waits until everything in the queue is processed."""
        await self._queue.join()

    async def _work(self) -> None:
        while True:
            lead_id = await self._queue.get()
            try:
                await self._pipeline.process(lead_id)
            except Exception:  # even the database failed; the lead is resumed at the next start
                log.exception("Lead %s: not processed", lead_id)
            finally:
                self._queue.task_done()
