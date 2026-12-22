import pytest
from conftest import make_extraction

from lead_intake.models import LeadIn, Status
from lead_intake.storage import Storage, make_dedup_key


def key(message="Hello", email=None, channel="form", idempotency_key=None):
    return make_dedup_key(LeadIn(message=message, email=email), channel, idempotency_key)


def test_new_lead_is_stored_as_received(storage):
    data = LeadIn(message=" Hi ", name="", email="a@b.example")
    lead, is_new = storage.add(data, "form", "k1")
    assert is_new
    assert storage.get(lead.id) == lead
    assert (lead.message, lead.name, lead.email) == ("Hi", None, "a@b.example")
    assert (lead.status, lead.attempts) == (Status.RECEIVED, 0)


def test_same_key_returns_the_first_lead(storage):
    first, _ = storage.add(LeadIn(message="one"), "form", "k1")
    second, is_new = storage.add(LeadIn(message="two"), "form", "k1")
    assert (second.id, second.message, is_new) == (first.id, "one", False)


def test_dedup_key_ignores_case_and_spaces():
    assert key("Hello  World", "A@b.example") == key(" hello\nworld ", "a@B.example")


@pytest.mark.parametrize("other", [key("Bye"), key(email="a@b.example")])
def test_dedup_key_differs_for_other_content(other):
    assert key() != other


def test_idempotency_key_replaces_the_content():
    assert key("one", idempotency_key="k") == key("two", idempotency_key="k")
    assert key(idempotency_key="k") != key(idempotency_key="k2")
    # A visitor of the public form must not be able to block a key of the webhook.
    assert key(idempotency_key="k", channel="form") != key(idempotency_key="k", channel="webhook")


def test_steps_are_recorded(storage, add_lead):
    lead_id = add_lead()
    storage.start(lead_id)
    storage.record_error(lead_id, "x" * 1000)
    storage.save_extraction(lead_id, make_extraction(budget_max=10.5))
    storage.save_row_ref(lead_id, "row 2")
    storage.mark_notified(lead_id)
    assert storage.get(lead_id).status is Status.PROCESSING
    storage.finish(lead_id, Status.DONE)
    lead = storage.get(lead_id)
    assert (lead.status, lead.attempts, len(lead.last_error)) == (Status.DONE, 1, 500)
    assert lead.extraction == make_extraction(budget_max=10.5)
    assert lead.sheet_row_ref == "row 2"
    assert lead.notified_at and lead.processed_at


def test_ids_with_status_are_oldest_first(storage, add_lead):
    ids = [add_lead(text) for text in ("one", "two", "three")]
    storage.finish(ids[1], Status.DONE)
    assert storage.ids_with_status(Status.RECEIVED, Status.PROCESSING) == [ids[0], ids[2]]


def test_data_survives_reopening(tmp_path):
    path = tmp_path / "new folder" / "leads.db"
    storage = Storage(path)
    lead, _ = storage.add(LeadIn(message="Hi"), "form", "k")
    storage.close()
    reopened = Storage(path)
    assert reopened.get(lead.id) == lead
    reopened.close()
