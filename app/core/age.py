from datetime import date

ADULT_AGE = 18


def age_on(birth_date: date, today: date) -> int:
    """Completed years. Someone born on 29 February ages on 1 March in other years."""
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (not had_birthday)
