import pytest

from app.core.errors import UnprocessableError
from app.core.ids import new_id
from app.core.logging import redact
from app.core.money import Money
from app.core.pagination import decode_cursor, encode_cursor, paginate


def test_new_id_is_time_ordered_uuid7() -> None:
    ids = [new_id() for _ in range(100)]
    assert ids == sorted(ids)
    assert ids[0].version == 7


def test_redact_masks_sensitive_keys_when_nested() -> None:
    event = redact(None, "info", {"email": "a@b.co", "ctx": {"Password": "x", "id": "1"}})
    assert event == {"email": "[redacted]", "ctx": {"Password": "[redacted]", "id": "1"}}


def test_cursor_round_trips() -> None:
    value = new_id()
    assert decode_cursor(encode_cursor(value)) == value


def test_decode_cursor_rejects_garbage() -> None:
    with pytest.raises(UnprocessableError):
        decode_cursor("not-a-cursor")


def test_paginate_reports_more_when_extra_row_selected() -> None:
    rows = [new_id() for _ in range(3)]
    page = paginate(rows, 2, key=lambda row: row)
    assert page.items == rows[:2]
    assert page.has_more
    assert page.next_cursor == encode_cursor(rows[1])


def test_paginate_has_no_cursor_on_last_page() -> None:
    rows = [new_id()]
    page = paginate(rows, 2, key=lambda row: row)
    assert (page.has_more, page.next_cursor) == (False, None)


def test_money_adds_cents_and_rejects_floats() -> None:
    assert Money(150) + Money(250) == Money(400)
    with pytest.raises(TypeError):
        Money(1.5)  # type: ignore[arg-type]
