"""Keeps customer contacts out of the log.

The service does not log contacts on purpose. This is a safety net for texts it does not control,
such as error messages and tracebacks of libraries.
"""

from __future__ import annotations

import logging
import re
from typing import Any

EMAIL = re.compile(r"([\w.+-])[\w.+-]*@([\w-]+(?:\.[\w-]+)+)")
IP_ADDRESS = r"\d{1,3}(?:\.\d{1,3}){3}\b"
PHONE = re.compile(rf"(?<![\w.])(?!{IP_ADDRESS})\+?\(?\d[\d\s().-]{{6,}}\d(?!\w)")


def mask(text: str) -> str:
    text = EMAIL.sub(r"\1***@\2", text)
    return PHONE.sub(lambda match: f"***{match.group()[-2:]}", text)


class MaskingFormatter(logging.Formatter):
    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        record.message = mask(record.message)  # not the whole line: the time looks like a phone
        return super().formatMessage(record)

    def formatException(self, ei: Any) -> str:  # noqa: N802
        return mask(super().formatException(ei))


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(MaskingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # INFO logs of HTTP clients contain request URLs, and a Bot API URL contains the bot token.
    for name in ("httpx", "httpx2", "httpcore", "anthropic", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
