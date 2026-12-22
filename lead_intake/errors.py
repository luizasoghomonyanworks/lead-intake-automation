"""One error type for every external step, so that the retry policy lives in one place."""

from __future__ import annotations


class StepError(Exception):
    """An external call failed. The message must not contain secrets or customer data."""

    def __init__(self, message: str, *, temporary: bool = False, retry_after: float = 0.0) -> None:
        super().__init__(message)
        self.temporary = temporary
        self.retry_after = retry_after


def parse_retry_after(value: object) -> float:
    try:
        return max(0.0, float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
