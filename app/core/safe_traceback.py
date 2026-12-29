"""Tracebacks without the text of errors that quote data (conventions section 9).

Database errors quote row values. Validation errors quote the rejected input."""

import logging
import traceback
from collections.abc import Iterator
from types import TracebackType

from asyncpg import InterfaceError, PostgresError
from fastapi.exceptions import ValidationException
from pydantic import ValidationError
from sqlalchemy.exc import StatementError

VALUE_QUOTING_ERRORS = (
    StatementError,
    PostgresError,
    InterfaceError,
    ValidationError,
    ValidationException,  # FastAPI's family, including ResponseValidationError
)

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def _chain(error: BaseException) -> Iterator[BaseException]:
    """The exception and everything a traceback would print with it, causes first."""
    seen: set[int] = set()

    def walk(current: BaseException | None) -> Iterator[BaseException]:
        if current is None or id(current) in seen:
            return
        seen.add(id(current))
        yield from walk(current.__cause__ or current.__context__)
        if isinstance(current, BaseExceptionGroup):
            for member in current.exceptions:
                yield from walk(member)
        yield current

    yield from walk(error)


def quotes_values(error: BaseException) -> bool:
    return any(isinstance(link, VALUE_QUOTING_ERRORS) for link in _chain(error))


def format_exception(exc_info: ExcInfo) -> str:
    """The usual traceback, unless an error that quotes data is involved. Then every message
    in the chain is left out, because a wrapping exception may repeat it: only types, frames
    and SQLSTATE."""
    error = exc_info[1]
    if not quotes_values(error):
        return "".join(traceback.format_exception(*exc_info)).rstrip()
    parts = []
    for link in _chain(error):
        name = f"{type(link).__module__}.{type(link).__qualname__}"
        sqlstate = getattr(link, "sqlstate", None)
        if sqlstate:
            name += f" (sqlstate {sqlstate})"
        parts.append("".join(traceback.format_tb(link.__traceback__)) + name)
    return "\n\n".join(parts)


class ScrubQuotedValues(logging.Filter):
    """The same rule for libraries that log through the standard library."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                type(arg).__name__ if isinstance(arg, BaseException) and quotes_values(arg) else arg
                for arg in record.args
            )
        if record.exc_info:
            kind, error, trace = record.exc_info
            if kind and error and quotes_values(error):
                record.exc_text = format_exception((kind, error, trace))
                record.exc_info = None
        return True
