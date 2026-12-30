"""What every password change does, whether the caller signed in or holds an emailed link."""

from datetime import datetime

from app.core.enums import OneTimeTokenKind
from app.models.identity import Profile, User
from app.repositories.identity_repo import IdentityRepository

PASSWORD_TOKEN_KINDS = (OneTimeTokenKind.PASSWORD_RESET, OneTimeTokenKind.TRAINER_SETUP)


def password_inputs(user: User, profile: Profile) -> list[str]:
    """Words the strength check treats as guessable."""
    return [value for value in (user.email, user.username) if value] + [
        profile.first_name,
        profile.last_name,
    ]


async def replace_password(
    repo: IdentityRepository, user: User, password_hash: str, at: datetime
) -> None:
    """The caller holds the user row lock, so no login can slip in with the old password."""
    user.password_hash = password_hash
    user.must_change_password = False
    user.password_changed_at = at
    await repo.flush()  # the row changes before sessions are revoked
    await repo.revoke_user_sessions(user.id, at)
    await repo.consume_one_time_tokens(user.id, PASSWORD_TOKEN_KINDS, at)
