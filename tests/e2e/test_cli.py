from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.bootstrap import Container
from app.cli import main
from app.core.enums import Role, UserStatus
from app.core.errors import ConflictError, UnprocessableError
from app.core.ids import new_id
from app.models.admin import AuditAction, AuditLog
from app.models.identity import User
from app.services.user_service import UserService
from tests.support import PASSWORD

ADMIN = {"email": "root@example.com", "first_name": "Ro", "last_name": "Ot"}


async def test_creates_an_active_audited_super_admin(bare_container: Container) -> None:
    user_id = await bare_container.users.create_super_admin(password=PASSWORD, **ADMIN)
    async with bare_container.db.transaction() as session:
        user = await session.get_one(User, user_id)
        actions = list(await session.scalars(select(AuditLog.action)))
    assert (user.role, user.status) == (Role.SUPER_ADMIN, UserStatus.ACTIVE)
    assert actions == [AuditAction.USER_CREATED]


async def test_refuses_a_duplicate_email_and_a_weak_password(bare_container: Container) -> None:
    await bare_container.users.create_super_admin(password=PASSWORD, **ADMIN)
    with pytest.raises(ConflictError):
        await bare_container.users.create_super_admin(password=PASSWORD, **ADMIN)
    with pytest.raises(UnprocessableError):
        await bare_container.users.create_super_admin(
            password="a" * 16, **{**ADMIN, "email": "two@example.com"}
        )


async def test_an_unrelated_integrity_error_is_not_reported_as_a_taken_email(
    bare_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(**_: object) -> None:
        raise IntegrityError("INSERT INTO audit_log", {}, Exception("constraint"))

    monkeypatch.setattr(bare_container.audit, "record", fail)
    with pytest.raises(IntegrityError):
        await bare_container.users.create_super_admin(password=PASSWORD, **ADMIN)


def test_cli_reads_the_password_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("UMS_SUPER_ADMIN_PASSWORD", "x" * 3)
    code = main(
        ["create-super-admin", "--email", "a@b.co", "--first-name", "A", "--last-name", "B"]
    )
    assert code == 1
    assert "WEAK_PASSWORD" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("email", "first_name"), [("no-at-sign", "A"), ("a@b.co", " "), ("a@b.co", "")]
)
def test_cli_rejects_details_nobody_could_sign_in_with(
    capsys: pytest.CaptureFixture[str], email: str, first_name: str
) -> None:
    code = main(
        ["create-super-admin", "--email", email, "--first-name", first_name, "--last-name", "B"]
    )
    assert code == 1
    assert "VALIDATION_ERROR" in capsys.readouterr().err


def test_cli_prints_the_new_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: list[dict[str, str]] = []
    new_admin = new_id()

    async def create(self: UserService, **details: str) -> UUID:
        created.append(details)
        return new_admin

    monkeypatch.setattr(UserService, "create_super_admin", create)
    monkeypatch.setenv("UMS_SUPER_ADMIN_PASSWORD", PASSWORD)
    code = main(
        ["create-super-admin", "--email", "a@b.co", "--first-name", " A ", "--last-name", "B"]
    )
    assert (code, capsys.readouterr().out.strip()) == (0, str(new_admin))
    assert created[0]["first_name"] == "A"
