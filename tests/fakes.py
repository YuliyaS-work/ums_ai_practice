import asyncio
import re

from app.core.errors import AppError, ExternalServiceError
from app.services.ports.approvals import Purchase
from app.services.ports.email_sender import Email, EmailDeliveryError
from app.services.ports.object_storage import StoredObject

TOKEN_IN_LINK = re.compile(r"#token=([A-Za-z0-9_-]+)")


class FakeEmailSender:
    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.failing = False

    async def send(self, email: Email) -> None:
        if self.failing:
            raise EmailDeliveryError("SMTPServerDisconnected")
        self.sent.append(email)


def token_in(email: Email) -> str:
    match = TOKEN_IN_LINK.search(email.body)
    assert match, "the email has no link"
    return match.group(1)


class FakeExecutor:
    def __init__(self) -> None:
        self.done: list[Purchase] = []
        self.failure: AppError | None = None

    async def execute(self, purchase: Purchase) -> None:
        if self.failure:
            raise self.failure
        await asyncio.sleep(0.05)  # holds the transaction open, so parallel approvals overlap
        self.done.append(purchase)


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.signing_fails = False

    async def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str:
        return self._signed(f"https://storage.test/{key}?put")

    async def presign_get(self, key: str, *, ttl_seconds: int) -> str:
        return self._signed(f"https://storage.test/{key}?get")

    def _signed(self, url: str) -> str:
        if self.signing_fails:
            raise ExternalServiceError("STORAGE_UNAVAILABLE", "File storage is unavailable")
        return url

    async def inspect(self, key: str) -> StoredObject | None:
        if key not in self.objects:
            return None
        body, content_type = self.objects[key]
        return StoredObject(len(body), content_type, body[:12])

    async def copy(self, source: str, target: str) -> bool:
        if source not in self.objects:
            return False
        self.objects[target] = self.objects[source]
        return True

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
