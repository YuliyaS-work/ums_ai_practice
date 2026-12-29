"""Database errors quote row values. None of them may reach the logs."""

import logging

import pytest
import structlog
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.logging import configure_logging
from app.db.unit_of_work import Database

VICTIM = "victim@example.com"


async def duplicate_email(db: Database) -> None:
    """PostgreSQL answers with `Key (email)=(...) already exists` in its error detail."""
    async with db.transaction() as session:
        await session.execute(text("CREATE TEMP TABLE t (email text UNIQUE) ON COMMIT DROP"))
        for _ in range(2):
            await session.execute(text("INSERT INTO t VALUES (:email)"), {"email": VICTIM})


async def invalid_value(db: Database) -> None:
    """PostgreSQL quotes the value in the message itself."""
    async with db.transaction() as session:
        await session.execute(text("SELECT CAST(CAST(:v AS text) AS integer)"), {"v": VICTIM})


async def test_engine_keeps_bound_values_out_of_error_text(db: Database) -> None:
    with pytest.raises(DBAPIError) as err:
        async with db.transaction() as session:
            await session.execute(text("SELECT 1 / 0, CAST(:v AS text)"), {"v": VICTIM})
    assert VICTIM not in str(err.value)


@pytest.mark.parametrize("failing", [duplicate_email, invalid_value])
async def test_a_logged_database_error_omits_row_values(
    db: Database, caplog: pytest.LogCaptureFixture, failing: object
) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)
    try:
        await failing(db)  # type: ignore[operator]
    except DBAPIError:
        structlog.get_logger().exception("query_failed")
    assert VICTIM not in caplog.text
    assert "query_failed" in caplog.text
    assert "sqlalchemy.exc." in caplog.text
    assert "sqlstate" in caplog.text


async def test_a_wrapped_database_error_is_scrubbed_too(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)
    try:
        try:
            await duplicate_email(db)
        except IntegrityError as err:
            raise RuntimeError(f"could not save: {err}") from err
    except RuntimeError:
        structlog.get_logger().exception("save_failed")
    assert "save_failed" in caplog.text
    assert VICTIM not in caplog.text


@pytest.mark.parametrize("logger", ["arq.worker", "uvicorn.error"])
async def test_third_party_loggers_omit_row_values(
    db: Database, caplog: pytest.LogCaptureFixture, logger: str
) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)
    try:
        await duplicate_email(db)
    except IntegrityError as err:
        logging.getLogger(logger).exception("failed, %s: %s", type(err).__name__, err)
    assert "failed, IntegrityError" in caplog.text
    assert VICTIM not in caplog.text


def test_other_errors_keep_their_message(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)
    try:
        raise ValueError("boom-detail")
    except ValueError:
        structlog.get_logger().exception("failed")
    assert "boom-detail" in caplog.text


@pytest.mark.parametrize("logger", ["arq.worker", "uvicorn.error"])
def test_third_party_loggers_omit_rejected_input(
    caplog: pytest.LogCaptureFixture, logger: str
) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)
    try:
        TypeAdapter(int).validate_python(VICTIM)
    except ValidationError as err:
        logging.getLogger(logger).exception("failed, %s: %s", type(err).__name__, err)
    assert "failed, ValidationError" in caplog.text
    assert VICTIM not in caplog.text
