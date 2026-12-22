import asyncio

import pytest

from lead_intake.intake import IntakeService
from lead_intake.models import LeadIn, Status


@pytest.fixture
async def service(storage, pipeline):
    service = IntakeService(storage, pipeline)
    yield service
    await service.stop()


async def test_submitted_lead_is_processed(service, storage):
    await service.start()
    lead, is_new = await service.submit(LeadIn(message="Hi"), "form")
    assert (is_new, lead.source) == (True, "form")
    await service.idle()
    assert await service.status(lead.id) is Status.DONE


async def test_repeated_request_is_not_processed_again(service, extractor):
    await service.start()
    first, _ = await service.submit(LeadIn(message="Hi", source="landing"), "form")
    second, is_new = await service.submit(LeadIn(message="hi "), "form")
    await service.idle()
    assert (second.id, is_new, first.source) == (first.id, False, "landing")
    assert len(extractor.calls) == 1


async def test_unfinished_leads_are_resumed_at_start(service, storage, add_lead, extractor):
    waiting, interrupted, done, failed = (add_lead(text) for text in ("a", "b", "c", "d"))
    storage.start(interrupted)
    storage.finish(done, Status.DONE)
    storage.finish(failed, Status.FAILED)
    await service.start()
    await service.idle()
    assert [lead.id for lead in extractor.calls] == [waiting, interrupted]
    assert storage.ids_with_status(Status.DONE) == [waiting, interrupted, done]


async def test_interrupted_lead_is_finished_after_a_restart(storage, pipeline, sheet):
    reached = asyncio.Event()
    append = sheet.append

    async def hang(row):
        reached.set()
        await asyncio.Event().wait()

    sheet.append = hang
    first = IntakeService(storage, pipeline)
    await first.start()
    lead, _ = await first.submit(LeadIn(message="Hi"), "form")
    await reached.wait()
    await first.stop()
    assert storage.get(lead.id).status is Status.PROCESSING

    sheet.append = append
    second = IntakeService(storage, pipeline)
    await second.start()
    await second.idle()
    await second.stop()
    assert storage.get(lead.id).status is Status.DONE
    assert len(sheet.calls) == 1


async def test_worker_survives_a_database_error(service, storage, monkeypatch):
    await service.start()
    monkeypatch.setattr(service._pipeline, "process", _broken(service._pipeline.process))
    first, _ = await service.submit(LeadIn(message="one"), "form")
    second, _ = await service.submit(LeadIn(message="two"), "form")
    await service.idle()
    assert await service.status(first.id) is Status.RECEIVED
    assert await service.status(second.id) is Status.DONE


def _broken(process):
    """Fails on the first call only."""
    calls = []

    async def wrapper(lead_id):
        calls.append(lead_id)
        if len(calls) == 1:
            raise OSError("disk full")
        return await process(lead_id)

    return wrapper
