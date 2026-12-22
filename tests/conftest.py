from datetime import UTC, datetime

import pytest

from lead_intake.errors import StepError
from lead_intake.models import Extraction, Lead, LeadIn, Service, Urgency
from lead_intake.pipeline import Pipeline
from lead_intake.storage import Storage, make_dedup_key

RECEIVED = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
DOWN = StepError("simulated outage", temporary=True)


def make_extraction(**changes) -> Extraction:
    fields = {
        "service": Service.WEBSITE,
        "summary": "A website for a bakery.",
        "email": "emma@bakery.example",
        "urgency": Urgency.MEDIUM,
        "is_spam": False,
    }
    return Extraction(**fields | changes)


def make_lead(**changes) -> Lead:
    fields = {
        "id": "lead_1",
        "received_at": RECEIVED,
        "source": "form",
        "name": None,
        "email": None,
        "message": "We need a website.",
    }
    return Lead(**fields | changes)


class Script:
    """Gives the prepared results in order; the last one repeats. Exceptions are raised."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def next(self, call):
        self.calls.append(call)
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, Exception):
            raise result
        return result


class FakeExtractor(Script):
    async def extract(self, lead):
        return self.next(lead)


class FakeSheet(Script):
    async def append(self, row):
        return self.next(row)


class FakeNotifier(Script):
    async def send(self, text):
        self.next(text)


@pytest.fixture
def storage():
    storage = Storage(":memory:")
    yield storage
    storage.close()


@pytest.fixture
def add_lead(storage):
    def add(message="We need a website.", **fields) -> str:
        data = LeadIn(message=message, **fields)
        return storage.add(data, "form", make_dedup_key(data, "form"))[0].id

    return add


@pytest.fixture
def extractor():
    return FakeExtractor(make_extraction())


@pytest.fixture
def sheet():
    return FakeSheet("row 2")


@pytest.fixture
def notifier():
    return FakeNotifier(None)


@pytest.fixture
def pauses():
    return []


@pytest.fixture
def pipeline(storage, extractor, sheet, notifier, pauses):
    async def sleep(seconds):
        pauses.append(seconds)

    return Pipeline(
        storage, extractor, sheet, notifier, hot_budget=5000, retry_delay=5, sleep=sleep
    )
