"""Log redaction works by key, so an object logged whole must not print personal data."""

from datetime import UTC, date, datetime

from app.api.v1.identity.schemas import ChildLoginRequest, DenyRequest
from app.core.enums import Gender
from app.core.ids import new_id
from app.core.logging import redact
from app.services.coach_service import CoachSummaryView
from app.services.dependent_service import DependentView, ProfileRef
from app.services.registration_service import Registration
from tests.support import new_password


def test_reprs_hide_names_birth_dates_and_contacts() -> None:
    born = date(2015, 3, 1)
    objects = [
        Registration(first_name="Zelda", last_name="Quill", birth_date=born, gender=Gender.FEMALE),
        DependentView(
            new_id(), "Zelda Quill", born, Gender.FEMALE, "North", "77", "Ora", "+100200", True, []
        ),
        ProfileRef(new_id(), "Zelda Quill"),
        CoachSummaryView(
            new_id(),
            new_id(),
            None,
            None,
            [],
            False,
            True,
            datetime(2000, 1, 1, tzinfo=UTC),
            user_id=new_id(),
            first_name="Zelda",
            last_name="Quill",
            email="zelda@example.com",
            phone="+100200",
        ),
    ]

    printed = repr(objects)

    for secret in ("Zelda", "Quill", "zelda@", "2015", "female", "North", "77'", "Ora'", "+100200"):
        assert secret not in printed


def test_request_bodies_and_logs_hide_child_data() -> None:
    printed = repr(
        [
            ChildLoginRequest(username="zelda_q", password=new_password()),
            DenyRequest(parent_note="Zelda is grounded"),
        ]
    )
    logged = redact(None, "info", {"parent_note": "Zelda is grounded"})

    assert "zelda" not in printed.lower()
    assert logged == {"parent_note": "[redacted]"}
