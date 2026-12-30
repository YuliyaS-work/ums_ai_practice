"""Log redaction works by key, so an object logged whole must not print personal data."""

from datetime import date

from app.core.enums import Gender
from app.core.ids import new_id
from app.services.dependent_service import DependentView, ProfileRef
from app.services.registration_service import Registration


def test_reprs_hide_names_birth_dates_and_contacts() -> None:
    born = date(2015, 3, 1)
    objects = [
        Registration(first_name="Zelda", last_name="Quill", birth_date=born, gender=Gender.FEMALE),
        DependentView(
            new_id(), "Zelda Quill", born, Gender.FEMALE, "North", "77", "Ora", "+100200", True, []
        ),
        ProfileRef(new_id(), "Zelda Quill"),
    ]

    printed = repr(objects)

    for secret in ("Zelda", "Quill", "2015", "female", "North", "77'", "Ora'", "+100200"):
        assert secret not in printed
