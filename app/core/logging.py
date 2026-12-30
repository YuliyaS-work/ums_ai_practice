import logging
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

from app.core.safe_traceback import ScrubQuotedValues, format_exception

REDACTED_KEYS = frozenset(
    {
        "authorization",
        "avatar_url",
        "birth_date",
        "client_ip",
        "code",
        "display_name",
        "email",
        "emergency_contact_name",
        "first_name",
        "identifier",
        "ip",
        "ip_hash",
        "jwt",
        "last_name",
        "notes",
        "parent_note",
        "password",
        "password_hash",
        "phone",
        "share_code",
        "token",
        "token_hash",
        "upload_url",
        "user_agent",
        "user_agent_hash",
        "username",
    }
)
# Catches new_password, access_token, jwt_secret, target_email, emergency_contact_phone, ...
REDACTED_SUFFIXES = ("_password", "_token", "_secret", "_email", "_phone")
_scrub = ScrubQuotedValues()


def redact(
    _logger: object, _method: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in event.items():
        event[key] = _redact_value(key, value)
    return event


def _redact_value(key: object, value: object) -> object:
    """Mask by key, looking through mappings and sequences. Nested containers are copied."""
    name = str(key).lower()
    if name in REDACTED_KEYS or name.endswith(REDACTED_SUFFIXES):
        return "[redacted]"
    if isinstance(value, Mapping):
        return {k: _redact_value(k, v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_value(key, item) for item in value]
    return value


def configure_logging() -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact,
            structlog.processors.ExceptionRenderer(format_exception),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    # These log exceptions themselves. Adding the same filter again is a no-op.
    for name in ("arq.worker", "uvicorn.error"):
        logging.getLogger(name).addFilter(_scrub)
