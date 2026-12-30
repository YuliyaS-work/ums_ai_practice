"""Passwords and tokens. The only module that imports argon2, zxcvbn, and jwt."""

import asyncio
import hashlib
import hmac
import re
import secrets
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from zxcvbn import zxcvbn

from app.core.clock import Clock
from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, UnprocessableError
from app.core.ids import new_id

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
ZXCVBN_MAX_LENGTH = 72
MIN_SCORE = 3
_UPLOAD_KEY = re.compile(r"uploads/([0-9a-f]{32})-([0-9a-f]{32})")


class Passwords:
    def __init__(self, workers: int, time_cost: int = 3) -> None:
        # Raise `time_cost` until one verification takes 100 ms on the target hardware.
        self._argon = PasswordHasher(time_cost=time_cost, memory_cost=64 * 1024, parallelism=4)
        # Bounded: each hash holds 64 MiB.
        self._hash_pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argon2")
        # zxcvbn writes to a module-level dictionary, so it gets one thread of its own.
        self._score_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zxcvbn")
        self._dummy_hash = self._argon.hash(secrets.token_urlsafe(32))

    async def hash(self, password: str) -> str:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._hash_pool, self._argon.hash, password)

    async def unusable_hash(self) -> str:
        """For an account that must set a password before it can sign in."""
        return await self.hash(secrets.token_urlsafe(32))

    async def verify(self, password_hash: str | None, password: str) -> bool:
        """A missing hash still costs one verification, so unknown accounts take as long."""
        loop = asyncio.get_running_loop()
        matched = await loop.run_in_executor(
            self._hash_pool, self._matches, password_hash or self._dummy_hash, password
        )
        return matched and password_hash is not None

    def needs_rehash(self, password_hash: str) -> bool:
        """True once the cost settings differ from those the hash was made with."""
        return self._argon.check_needs_rehash(password_hash)

    async def validate_new(self, password: str, user_inputs: Sequence[str] = ()) -> None:
        if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
            raise _weak("Password must have 12 to 128 characters")
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            self._score_pool, zxcvbn, password[:ZXCVBN_MAX_LENGTH], list(user_inputs)
        )
        if result["score"] < MIN_SCORE:
            raise _weak("Password is too easy to guess")

    def close(self) -> None:
        self._hash_pool.shutdown()
        self._score_pool.shutdown()

    def _matches(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False


def _weak(message: str) -> UnprocessableError:
    return UnprocessableError("WEAK_PASSWORD", message)


@dataclass(frozen=True)
class AccessClaims:
    user_id: UUID
    role: Role
    trainer_id: UUID | None


class TokenCodec:
    def __init__(self, secret: str, access_ttl_seconds: int, clock: Clock) -> None:
        self._secret = secret
        # HS256 is HMAC-SHA256 too, so hashing caller text with `secret` would sign it.
        self._pseudonym_key = hmac.new(
            secret.encode(), b"client-pseudonym", hashlib.sha256
        ).digest()
        self._upload_key = hmac.new(secret.encode(), b"upload-key", hashlib.sha256).digest()
        self._ttl = timedelta(seconds=access_ttl_seconds)
        self._clock = clock
        self.access_ttl_seconds = access_ttl_seconds

    def issue_access(self, claims: AccessClaims) -> str:
        now = self._clock.now()
        payload: dict[str, object] = {
            "sub": str(claims.user_id),
            "role": claims.role.value,
            "trainer_id": str(claims.trainer_id) if claims.trainer_id else None,
            "jti": str(new_id()),
            "iat": int(now.timestamp()),
            "exp": int((now + self._ttl).timestamp()),
        }
        return jwt.encode(payload, self._secret, algorithm="HS256")

    def decode_access(self, token: str) -> AccessClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                # Expiry is checked below against the injected clock.
                options={"require": ["sub", "exp"], "verify_exp": False, "verify_iat": False},
            )
            if payload["exp"] <= self._clock.now().timestamp():
                raise NotAuthenticatedError()
            trainer_id = payload.get("trainer_id")
            return AccessClaims(
                user_id=UUID(payload["sub"]),
                role=Role(payload["role"]),
                trainer_id=UUID(trainer_id) if trainer_id else None,
            )
        except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as err:
            raise NotAuthenticatedError() from err

    def new_opaque_token(self) -> str:
        return secrets.token_urlsafe(32)

    def new_upload_key(self, user_id: UUID) -> str:
        """Random-looking and free of personal data, yet only its owner can confirm it."""
        nonce = secrets.token_hex(16)
        return f"uploads/{nonce}-{self._upload_tag(user_id, nonce)}"

    def owns_upload_key(self, user_id: UUID, key: str) -> bool:
        match = _UPLOAD_KEY.fullmatch(key)
        return match is not None and hmac.compare_digest(
            match[2], self._upload_tag(user_id, match[1])
        )

    def _upload_tag(self, user_id: UUID, nonce: str) -> str:
        message = f"{user_id}:{nonce}".encode()
        return hmac.new(self._upload_key, message, hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def pseudonymise(self, value: str | None) -> str | None:
        """Keyed, so stored IP and user-agent hashes cannot be reversed by guessing."""
        if value is None:
            return None
        return hmac.new(self._pseudonym_key, value.encode(), hashlib.sha256).hexdigest()
