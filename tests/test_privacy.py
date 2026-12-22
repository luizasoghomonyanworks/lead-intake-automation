import logging
import sys

import pytest

from lead_intake.privacy import MaskingFormatter, mask


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("from emma.clarke@bakery.example now", "from e***@bakery.example now"),
        ("call +1 (555) 010-0142.", "call ***42."),
        ("call 5550100142", "call ***42"),
        ("Lead lead_1234567890123456: done", "Lead lead_1234567890123456: done"),
        ("running on http://127.0.0.1:8000", "running on http://127.0.0.1:8000"),
        ("HTTP 529, attempt 3", "HTTP 529, attempt 3"),
    ],
)
def test_mask(text, expected):
    assert mask(text) == expected


def test_formatter_masks_message_and_traceback_but_not_the_time():
    try:
        raise ValueError("bad value emma@bakery.example")
    except ValueError:
        error = sys.exc_info()
    record = logging.LogRecord("x", logging.ERROR, "f", 1, "phone %s", ("+15550100142",), error)
    text = MaskingFormatter("%(asctime)s %(message)s").format(record)
    assert text.startswith("20")
    assert "phone ***42" in text and "e***@bakery.example" in text
    assert "15550100142" not in text and "emma@" not in text
