from datetime import date

import pytest

from app.services.audit_partitions import month_after
from app.services.audit_service import assert_no_personal_data


@pytest.mark.parametrize(("months", "expected"), [(0, date(2026, 11, 1)), (2, date(2027, 1, 1))])
def test_month_after_crosses_the_year(months: int, expected: date) -> None:
    assert month_after(date(2026, 11, 30), months) == expected


@pytest.mark.parametrize(
    "details",
    [{"email": "x"}, {"changed": {"phone": "1"}}, {"note": "a@b.co"}, {"items": [{"name": "x"}]}],
)
def test_audit_details_reject_personal_data(details: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        assert_no_personal_data(details)


def test_audit_details_accept_ids_and_field_names() -> None:
    assert_no_personal_data({"fields": ["email", "phone"], "family_id": "abc"})
