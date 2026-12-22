import pytest
from conftest import DOWN, make_extraction

from lead_intake.errors import StepError
from lead_intake.models import Status


async def test_successful_lead(pipeline, storage, add_lead, sheet, notifier):
    lead_id = add_lead(name="Emma")
    assert await pipeline.process(lead_id) is Status.DONE
    lead = storage.get(lead_id)
    assert (lead.status, lead.sheet_row_ref, lead.attempts) == (Status.DONE, "row 2", 0)
    assert lead.extraction.contact_name == "Emma"
    assert lead.notified_at and lead.processed_at
    assert (sheet.calls[0]["priority"], len(notifier.calls)) == ("warm", 1)


async def test_spam_is_written_down_without_a_notification(
    pipeline, storage, add_lead, extractor, sheet, notifier
):
    extractor.results = [make_extraction(is_spam=True)]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.DONE
    assert sheet.calls[0]["priority"] == "spam"
    assert notifier.calls == []


async def test_temporary_error_is_retried_with_growing_pauses(
    pipeline, storage, add_lead, extractor, pauses
):
    extractor.results = [DOWN, DOWN, make_extraction()]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.DONE
    assert pauses == [5, 10]
    assert storage.get(lead_id).attempts == 2


async def test_pause_requested_by_the_service_is_respected(pipeline, add_lead, notifier, pauses):
    notifier.results = [StepError("limit", temporary=True, retry_after=30), None]
    assert await pipeline.process(add_lead()) is Status.DONE
    assert pauses == [30]


async def test_too_long_pause_is_not_waited_for(pipeline, add_lead, notifier, pauses):
    notifier.results = [StepError("limit", temporary=True, retry_after=600)]
    assert await pipeline.process(add_lead()) is Status.FAILED
    assert pauses == []


@pytest.mark.parametrize(("error", "calls"), [(DOWN, 3), (StepError("no tool call"), 1)])
async def test_failed_extraction_goes_to_a_person(
    pipeline, storage, add_lead, extractor, sheet, notifier, error, calls
):
    extractor.results = [error]
    lead_id = add_lead("Please call me back")
    assert await pipeline.process(lead_id) is Status.NEEDS_REVIEW
    lead = storage.get(lead_id)
    assert (lead.status, lead.last_error) == (Status.NEEDS_REVIEW, f"extract: {error}")
    assert len(extractor.calls) == calls
    assert sheet.calls[0]["priority"] == "NEEDS REVIEW"
    assert sheet.calls[0]["raw_message"] == "Please call me back"
    assert "Please call me back" in notifier.calls[0]


async def test_table_failure(pipeline, storage, add_lead, sheet, notifier):
    sheet.results = [DOWN]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.FAILED
    lead = storage.get(lead_id)
    assert (lead.status, lead.last_error) == (Status.FAILED, "table: simulated outage")
    assert (len(sheet.calls), len(notifier.calls)) == (3, 0)


async def test_repeat_after_failed_notification_does_only_the_missing_step(
    pipeline, storage, add_lead, extractor, sheet, notifier
):
    notifier.results = [DOWN, DOWN, DOWN, None]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.FAILED
    assert await pipeline.process(lead_id) is Status.DONE
    assert (len(extractor.calls), len(sheet.calls), len(notifier.calls)) == (1, 1, 4)


async def test_repeat_of_a_finished_lead_changes_nothing(pipeline, add_lead, sheet, notifier):
    lead_id = add_lead()
    await pipeline.process(lead_id)
    await pipeline.process(lead_id)
    assert (len(sheet.calls), len(notifier.calls)) == (1, 1)


async def test_review_row_is_not_contradicted_by_a_later_run(
    pipeline, storage, add_lead, extractor, notifier
):
    extractor.results = [StepError("no tool call"), make_extraction()]
    notifier.results = [StepError("chat not found"), None]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.FAILED
    assert await pipeline.process(lead_id) is Status.NEEDS_REVIEW
    assert len(extractor.calls) == 1
    assert "NEEDS REVIEW" in notifier.calls[-1]


async def test_without_telegram_the_lead_is_done(pipeline, storage, add_lead, caplog):
    pipeline._notifier = None
    caplog.set_level("INFO")
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.DONE
    assert storage.get(lead_id).notified_at is None
    assert "Telegram is not configured" in caplog.text


async def test_unexpected_error_marks_the_lead_as_failed(pipeline, storage, add_lead, sheet):
    sheet.results = [KeyError("bug")]
    lead_id = add_lead()
    assert await pipeline.process(lead_id) is Status.FAILED
    assert storage.get(lead_id).last_error == "unexpected KeyError"


async def test_log_has_no_customer_data(pipeline, add_lead, extractor, caplog):
    caplog.set_level("DEBUG")
    extractor.results = [DOWN, make_extraction(phone="+15550100142")]
    await pipeline.process(add_lead("Private text", name="Emma", email="emma@bakery.example"))
    for secret in ("Private text", "Emma", "emma@", "5550100142"):
        assert secret not in caplog.text
