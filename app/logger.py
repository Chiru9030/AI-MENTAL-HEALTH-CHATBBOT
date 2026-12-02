"""Structured JSON logging with stdlib logging handler and sensitive field redaction."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

_REDACTED_KEYS = frozenset({"password", "token", "secret", "authorization", "api_key", "message", "note"})

_LOGGER = logging.getLogger("serenemind-ai")
if not _LOGGER.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _LOGGER.addHandler(_handler)
    _LOGGER.setLevel(logging.INFO)
    _LOGGER.propagate = False


def log_event(level: str, event: str, **fields: Any) -> None:
    safe_fields: dict[str, Any] = {}
    for k, v in fields.items():
        if k.lower() in _REDACTED_KEYS:
            safe_fields[k] = "[REDACTED]"
        elif v is not None:
            safe_fields[k] = v

    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": level.lower(),
        "service": "serenemind-ai",
        "event": event,
        **safe_fields,
    }
    msg = json.dumps(record, default=str)
    lvl = level.lower()
    if lvl in ("warn", "warning"):
        _LOGGER.warning(msg)
    elif lvl == "error":
        _LOGGER.error(msg)
    else:
        _LOGGER.info(msg)
