import asyncio
from collections.abc import Coroutine, Iterable
from datetime import date
from typing import Any

from app.bootstrap import Container
from app.core.enums import Gender
from app.core.errors import AppError
from app.models.identity import ShareLink, User
from app.services.auth_service import ClientInfo
from app.services.registration_service import Registration
from tests.e2e.test_registration import coach_link, static_link
from tests.factories import create_coach, create_trainer, new_email
from tests.support import new_password


async def outcomes(calls: Iterable[Coroutine[Any, Any, object]]) -> list[str]:
    results = await asyncio.gather(*calls, return_exceptions=True)
    return sorted(r.code if isinstance(r, AppError) else type(r).__name__ for r in results)


async def test_twenty_uses_of_a_coach_link_give_exactly_one_success(
    bare_container: Container,
) -> None:
    trainer = await create_trainer(bare_container)
    email = new_email()
    link = await coach_link(bare_container, trainer.id, email)
    data = Registration(email=email, password=new_password(), first_name="Sam", last_name="Lee")

    got = await outcomes(
        bare_container.registration.register(link.code, data, ClientInfo()) for _ in range(20)
    )

    assert got == ["LoginResult", *["SHARE_LINK_INVALID"] * 19]


async def test_parallel_sign_ups_on_a_static_link_lose_no_count(
    bare_container: Container,
) -> None:
    link = await static_link(bare_container, (await create_trainer(bare_container)).id)

    def data() -> Registration:
        return Registration(
            email=new_email(),
            password=new_password(),
            first_name="Sam",
            last_name="Lee",
            birth_date=date(1990, 1, 1),
            gender=Gender.UNDISCLOSED,
        )

    got = await outcomes(
        bare_container.registration.register(link.code, data(), ClientInfo()) for _ in range(20)
    )

    assert got == ["LoginResult"] * 20
    async with bare_container.db.transaction() as session:
        assert (await session.get_one(ShareLink, link.id)).use_count == 20


async def test_twenty_redemptions_of_a_coach_link_give_one_success(
    bare_container: Container,
) -> None:
    old = await create_trainer(bare_container)
    new = await create_trainer(bare_container)
    coach = await create_coach(bare_container, old.id, active=False)
    async with bare_container.db.transaction() as session:
        (await session.get_one(User, coach.id)).is_email_verified = True
    link = await coach_link(bare_container, new.id, coach.email)

    got = await outcomes(
        bare_container.registration.redeem(link.code, coach.id, Registration(), ClientInfo())
        for _ in range(20)
    )

    assert got == ["Redemption", *["SHARE_LINK_INVALID"] * 19]


async def test_parallel_sign_ups_with_one_email_create_one_account(
    bare_container: Container,
) -> None:
    link = await static_link(bare_container, (await create_trainer(bare_container)).id)
    data = Registration(
        email=new_email(),
        password=new_password(),
        first_name="Sam",
        last_name="Lee",
        birth_date=date(1990, 1, 1),
        gender=Gender.UNDISCLOSED,
    )

    got = await outcomes(
        bare_container.registration.register(link.code, data, ClientInfo()) for _ in range(5)
    )

    assert got == [*["ACCOUNT_EXISTS"] * 4, "LoginResult"]
