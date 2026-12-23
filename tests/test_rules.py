from datetime import date

import pytest
from conftest import make_extraction, make_lead

from lead_intake.models import Priority
from lead_intake.rules import (
    clean_budget,
    clean_deadline,
    clean_email,
    clean_phone,
    clean_text,
    decide_priority,
    normalize,
)


@pytest.mark.parametrize("email", ["a@b.example", "first.last+tag@mail.example.org"])
def test_valid_email_is_kept(email):
    assert clean_email(f" {email} ") == email


@pytest.mark.parametrize(
    "email", ["", None, "a@b", "a b@c.example", "a@b..example", "@b.example", "a@b@c.example"]
)
def test_invalid_email_becomes_none(email):
    assert clean_email(email) is None


@pytest.mark.parametrize(
    ("phone", "expected"),
    [
        ("+1 (555) 010-0199", "+15550100199"),
        ("555-01-02", "5550102"),
        ("55 50 10", None),
        ("+" + "1" * 21, None),
        ("call me", None),
        (None, None),
    ],
)
def test_phone(phone, expected):
    assert clean_phone(phone) == expected


@pytest.mark.parametrize(
    ("budget", "expected"),
    [
        ((4000, 5000), (4000, 5000)),
        ((5000, 4000), (4000, 5000)),
        ((None, 4000), (None, 4000)),
        ((-1, 4000), (None, 4000)),
    ],
)
def test_budget(budget, expected):
    assert clean_budget(*budget) == expected


@pytest.mark.parametrize(
    ("deadline", "expected"),
    [
        ("2027-01-31", "2027-01-31"),
        ("2026-12-21", "2026-12-21"),
        ("2026-12-20", None),
        ("2027-02-30", None),
        ("next month", None),
        (None, None),
    ],
)
def test_deadline(deadline, expected):
    assert clean_deadline(deadline, date(2026, 12, 22)) == expected


def test_text_is_trimmed_and_cut():
    assert clean_text(" a \n b ", 10) == "a b"
    assert clean_text("x" * 20, 10) == "x" * 9 + "…"
    assert clean_text("  ", 10) is None


def test_normalize_cleans_every_field():
    raw = make_extraction(
        summary="word " * 100,
        details="word " * 200,
        phone="+1 555 010 0142",
        budget_min=5000,
        budget_max=4000,
        budget_currency="usd",
        deadline="2020-01-01",
        deadline_text="as soon as you can",
        language="English",
        missing_info=["budget", " ", *["more"] * 20],
    )
    result = normalize(raw, make_lead())
    assert len(result.summary) <= 200 and len(result.details) <= 400
    assert result.phone == "+15550100142"
    assert (result.budget_min, result.budget_max) == (4000, 5000)
    assert result.budget_currency is None and result.language is None
    assert (result.deadline, result.deadline_text) == (None, "as soon as you can")
    assert result.missing_info[0] == "budget"
    assert "" not in result.missing_info and len(result.missing_info) == 9


def test_form_fields_win_over_the_text():
    raw = make_extraction(contact_name="Bob", email="bob@old.example")
    result = normalize(raw, make_lead(name="Emma", email="emma@new.example"))
    assert (result.contact_name, result.email) == ("Emma", "emma@new.example")


def test_broken_form_email_falls_back_to_the_text():
    raw = make_extraction(email="emma@bakery.example")
    result = normalize(raw, make_lead(email="emma@bakery"))
    assert (result.email, result.missing_info) == ("emma@bakery.example", [])


def test_broken_email_becomes_a_question():
    result = normalize(make_extraction(email=None), make_lead(email="emma@bakery"))
    assert result.email is None
    assert result.missing_info == ["a valid email address (got: emma@bakery)"]


def test_broken_email_question_replaces_the_models_wording_and_goes_first():
    raw = make_extraction(email=None, missing_info=["budget", "Valid email address", "phone"])
    result = normalize(raw, make_lead(email="emma@bakery"))
    assert result.missing_info == ["a valid email address (got: emma@bakery)", "budget", "phone"]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"is_spam": True, "urgency": "high"}, Priority.SPAM),
        ({"urgency": "high", "email": None}, Priority.HOT),
        ({"budget_max": 5000, "budget_currency": "EUR"}, Priority.HOT),
        ({"budget_max": 4999, "budget_currency": "EUR"}, Priority.WARM),
        ({"budget_max": 90000, "budget_currency": "JPY"}, Priority.WARM),
        ({"budget_max": 90000}, Priority.WARM),
        ({"email": None}, Priority.COLD),
        ({"email": None, "phone": "+15550100142"}, Priority.WARM),
        ({}, Priority.WARM),
    ],
)
def test_priority(changes, expected):
    assert decide_priority(make_extraction(**changes), hot_budget=5000) is expected
