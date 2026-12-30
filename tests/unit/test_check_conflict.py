from datetime import UTC, datetime, time, timedelta, timezone

import pytest

from app.services.availability_service import Window, check_conflict

MONDAY = datetime(2027, 1, 4, tzinfo=UTC)
EVENING = [Window(0, time(16), time(18))]


def at(value: str) -> datetime:
    return datetime.combine(MONDAY.date(), time.fromisoformat(value), UTC)


@pytest.mark.parametrize(
    ("start", "end", "conflict"),
    [
        ("15:59", "17:00", True),
        ("16:00", "17:00", False),
        ("17:00", "18:00", False),
        ("17:00", "18:01", True),
        ("18:00", "19:00", True),
    ],
)
def test_boundaries_to_the_minute(start: str, end: str, conflict: bool) -> None:
    assert check_conflict(EVENING, at(start), at(end)) is conflict


@pytest.mark.parametrize(("second_start", "conflict"), [(time(17), False), (time(17, 1), True)])
def test_adjacent_windows_cover_and_a_gap_conflicts(second_start: time, conflict: bool) -> None:
    windows = [Window(0, time(16), time(17)), Window(0, second_start, time(18))]
    assert check_conflict(windows, at("16:00"), at("18:00")) is conflict


@pytest.mark.parametrize(("end", "conflict"), [("17:00", False), ("17:01", True)])
def test_an_unavailable_window_conflicts_when_touched_inside(end: str, conflict: bool) -> None:
    windows = [*EVENING, Window(0, time(17), time(17, 30), is_available=False)]
    assert check_conflict(windows, at("16:00"), at(end)) is conflict


def test_no_windows_another_weekday_and_crossing_midnight_conflict() -> None:
    all_day = [Window(d, time(0), time(23, 59)) for d in (0, 1)]
    tuesday = [Window(1, time(16), time(18))]

    assert check_conflict([], at("16:00"), at("17:00"))
    assert check_conflict(tuesday, at("16:00"), at("17:00"))
    assert check_conflict(all_day, at("23:00"), at("23:00") + timedelta(hours=2))


def test_times_are_compared_in_the_timezone_of_the_start() -> None:
    # A fixed offset: named zones need the tzdata package on Windows.
    warsaw_winter = timezone(timedelta(hours=1))
    start = datetime(2027, 1, 4, 16, tzinfo=warsaw_winter)

    assert not check_conflict(EVENING, start, at("17:00"))  # 18:00 local
    assert check_conflict(EVENING, start, at("17:01"))
