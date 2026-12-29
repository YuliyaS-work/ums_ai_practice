import secrets
from datetime import UTC, datetime

import pytest

from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, UnprocessableError
from app.core.ids import new_id
from app.core.security import AccessClaims, Passwords, TokenCodec
from tests.support import PASSWORD, FakeClock

SECRET = secrets.token_hex(32)


@pytest.fixture(scope="module")
def passwords() -> Passwords:
    return Passwords(workers=2)


async def test_verify_matches_only_the_right_password(passwords: Passwords) -> None:
    hashed = await passwords.hash(PASSWORD)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert await passwords.verify(hashed, PASSWORD)
    assert not await passwords.verify(hashed, PASSWORD[::-1])


async def test_verify_is_false_when_account_is_missing(passwords: Passwords) -> None:
    assert not await passwords.verify(None, PASSWORD)


@pytest.mark.parametrize("password", ["short", "a" * 16, "password" + "1234"])
async def test_validate_new_rejects_weak_passwords(passwords: Passwords, password: str) -> None:
    with pytest.raises(UnprocessableError) as err:
        await passwords.validate_new(password)
    assert err.value.code == "WEAK_PASSWORD"


async def test_validate_new_accepts_passwords_longer_than_72_characters(
    passwords: Passwords,
) -> None:
    await passwords.validate_new("Tr0ub4dor&3-gravel-umbrella-" * 4)


def codec(clock: FakeClock) -> TokenCodec:
    return TokenCodec(SECRET, 900, clock)


def test_access_token_round_trips_claims() -> None:
    clock = FakeClock(datetime.now(UTC))
    claims = AccessClaims(new_id(), Role.TRAINER, new_id())
    assert codec(clock).decode_access(codec(clock).issue_access(claims)) == claims


def test_access_token_expires_after_15_minutes() -> None:
    clock = FakeClock(datetime.now(UTC))
    token = codec(clock).issue_access(AccessClaims(new_id(), Role.PLAYER, None))
    clock.advance(seconds=899)
    codec(clock).decode_access(token)
    clock.advance(seconds=1)
    with pytest.raises(NotAuthenticatedError):
        codec(clock).decode_access(token)


def test_decode_rejects_a_token_signed_with_another_secret() -> None:
    clock = FakeClock(datetime.now(UTC))
    token = TokenCodec(secrets.token_hex(32), 900, clock).issue_access(
        AccessClaims(new_id(), Role.PLAYER, None)
    )
    with pytest.raises(NotAuthenticatedError):
        codec(clock).decode_access(token)


async def test_closing_stops_the_hashing_threads() -> None:
    passwords = Passwords(workers=1)
    passwords.close()
    with pytest.raises(RuntimeError):
        await passwords.hash(PASSWORD)


@pytest.mark.parametrize("token", ["", "not-a-token", "a.b.c"])
def test_decode_rejects_a_malformed_token(token: str) -> None:
    with pytest.raises(NotAuthenticatedError):
        codec(FakeClock(datetime.now(UTC))).decode_access(token)


def test_stored_digests_do_not_reveal_the_input() -> None:
    tokens = codec(FakeClock(datetime.now(UTC)))
    opaque = tokens.new_opaque_token()
    assert tokens.hash_token(opaque) != opaque
    assert tokens.pseudonymise(None) is None
    other = TokenCodec(secrets.token_hex(32), 900, FakeClock(datetime.now(UTC)))
    assert tokens.pseudonymise("203.0.113.7") != other.pseudonymise("203.0.113.7")
