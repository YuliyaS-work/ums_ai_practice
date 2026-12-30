"""IANA timezone names. `tzdata` provides them where the system has none (Windows)."""

from functools import lru_cache
from zoneinfo import available_timezones

# Files some systems list that name no place.
_NOT_ZONES = frozenset({"Factory", "localtime", "posixrules"})


@lru_cache
def _known() -> frozenset[str]:
    return frozenset(available_timezones()) - _NOT_ZONES


def require_timezone(name: str) -> str:
    if name not in _known():
        raise ValueError("Unknown timezone")
    return name
