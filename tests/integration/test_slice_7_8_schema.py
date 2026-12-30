from datetime import time
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.bootstrap import Container
from app.core.enums import AvailabilitySubject
from app.core.ids import new_id
from app.db.errors import violated_constraint
from app.models.identity import AvailabilityWindow


async def add_window(
    container: Container, subject: UUID, start: int, end: int, day: int = 0
) -> None:
    async with container.db.transaction() as session:
        session.add(
            AvailabilityWindow(
                subject_type=AvailabilitySubject.PLAYER,
                subject_id=subject,
                weekday=day,
                start_time=time(start),
                end_time=time(end),
            )
        )


async def test_database_refuses_overlapping_windows(bare_container: Container) -> None:
    subject = new_id()
    await add_window(bare_container, subject, 16, 18)
    await add_window(bare_container, subject, 18, 19)  # touching is not overlapping
    await add_window(bare_container, subject, 16, 18, day=1)
    await add_window(bare_container, new_id(), 16, 18)
    with pytest.raises(IntegrityError) as caught:
        await add_window(bare_container, subject, 17, 20)
    assert violated_constraint(caught.value) == "ex_availability_windows_no_overlap"


async def test_database_refuses_a_backwards_window(bare_container: Container) -> None:
    with pytest.raises(IntegrityError):
        await add_window(bare_container, new_id(), 18, 16)
