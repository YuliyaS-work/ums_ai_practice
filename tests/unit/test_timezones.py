from zoneinfo import ZoneInfo

import pytest

from app.core.timezones import require_timezone


def test_accepts_an_iana_name() -> None:
    assert ZoneInfo(require_timezone("Europe/Warsaw"))


@pytest.mark.parametrize(
    "name", ["", "Mars/Base", "europe/warsaw", "localtime", "../UTC", "+03:00"]
)
def test_refuses_anything_else(name: str) -> None:
    with pytest.raises(ValueError, match="Unknown timezone"):
        require_timezone(name)
