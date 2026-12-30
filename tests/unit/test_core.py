import secrets
from datetime import date

import pytest
from pydantic import ValidationError

from app.api.middleware import loggable_path
from app.core.age import age_on
from app.core.config import Settings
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


def test_redact_masks_sensitive_keys_inside_lists() -> None:
    members = [{"email": "a@b.co", "id": "1"}]
    event = redact(None, "info", {"members": members, "batch": ([{"token": "t"}],)})
    assert event == {
        "members": [{"email": "[redacted]", "id": "1"}],
        "batch": [[{"token": "[redacted]"}]],
    }
    assert members == [{"email": "a@b.co", "id": "1"}], "the caller's data must not change"


def test_redact_accepts_non_string_keys_inside_lists() -> None:
    event = redact(None, "info", {"rows": [{1: "one"}]})
    assert event == {"rows": [{1: "one"}]}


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


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "new_password",
        "current_password",
        "password_hash",
        "token",
        "access_token",
        "refresh_token",
        "submission_token",
        "token_hash",
        "jwt_secret",
        "share_code",
        "code",
        "email",
        "new_email",
        "target_email",
        "username",
        "identifier",
        "phone",
        "emergency_contact_phone",
        "birth_date",
        "notes",
        "first_name",
        "last_name",
        "display_name",
        "emergency_contact_name",
    ],
)
def test_redact_masks_every_sensitive_field_name(key: str) -> None:
    assert redact(None, "info", {key: "value"}) == {key: "[redacted]"}


def test_redact_keeps_fields_that_only_mention_a_credential() -> None:
    event = {"token_amount": 5, "setup_token_id": "1", "is_email_verified": True}
    assert redact(None, "info", dict(event)) == event


@pytest.mark.parametrize(
    "key", ["ip", "client_ip", "ip_hash", "user_agent", "user_agent_hash", "jwt"]
)
def test_redact_masks_client_details(key: str) -> None:
    assert redact(None, "info", {key: "value"}) == {key: "[redacted]"}


def test_share_codes_are_masked_in_logged_paths() -> None:
    code = secrets.token_urlsafe(16)
    assert code not in loggable_path(f"/api/v1/public/share-links/{code}")


@pytest.mark.parametrize(
    ("born", "age"), [(date(2008, 6, 15), 18), (date(2008, 6, 16), 17), (date(2008, 2, 29), 18)]
)
def test_age_counts_completed_years(born: date, age: int) -> None:
    assert age_on(born, date(2026, 6, 15)) == age


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"s3_endpoint_url": "http://storage.example.com"}, "https"),
        ({"s3_access_key": "only-a-key"}, "together"),
    ],
)
def test_unsafe_storage_settings_are_refused(values: dict[str, str], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(jwt_secret=secrets.token_urlsafe(48), **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *[
            (name, value)
            for name in ("upload_url_ttl_seconds", "download_url_ttl_seconds")
            for value in (0, -5, 604_801)
        ],
        ("access_token_ttl_seconds", 0),
        ("refresh_token_ttl_days", 0),
    ],
)
def test_lifetimes_that_cannot_work_are_refused(name: str, value: int) -> None:
    with pytest.raises(ValidationError, match=name):
        Settings(jwt_secret=secrets.token_urlsafe(48), **{name: value})  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["avatar_url", "upload_url"])
def test_redact_masks_signed_urls(key: str) -> None:
    assert redact(None, "info", {key: "value"}) == {key: "[redacted]"}
