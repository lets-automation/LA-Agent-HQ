"""One logging setup for the API and the worker.

httpx/httpcore log every request URL at INFO. Some URLs carry secrets (the Telegram bot token is part of every Bot
API URL; webhook URLs can embed keys), so those loggers stay at WARNING: hard rule 2, never log secrets.
Routine webhook tokens travel in the URL path, so the access log masks them.
"""

from __future__ import annotations

import logging
import re

QUIET = ("httpx", "httpcore", "hpack", "websockets", "multipart")
SECRET_PATHS = re.compile(r"(/hooks/)[^/?\s\"]+")


def redact(text: str) -> str:
    return SECRET_PATHS.sub(lambda m: m.group(1) + "REDACTED", text)


class RedactSecretPaths(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(RedactSecretPaths())
