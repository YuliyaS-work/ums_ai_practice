"""The adapter against the local S3 server: the upload rules live in its signatures."""

import secrets

import httpx
import pytest

from app.bootstrap import build_storage
from app.core.config import Settings
from app.core.errors import ExternalServiceError
from app.services.ports.object_storage import ObjectStorage

PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


@pytest.fixture
def storage(settings: Settings) -> ObjectStorage:
    return build_storage(settings)


def new_key() -> str:
    return f"uploads/{secrets.token_hex(16)}"


async def put(url: str, body: bytes, content_type: str = "image/png") -> int:
    async with httpx.AsyncClient() as client:
        response = await client.put(url, content=body, headers={"Content-Type": content_type})
    return response.status_code


async def test_signed_upload_fixes_size_and_type(storage: ObjectStorage) -> None:
    key = new_key()
    url = storage.presign_put(key, content_type="image/png", size_bytes=len(PNG), ttl_seconds=60)
    assert await put(url, PNG + b"x") == 403
    assert await put(url, PNG, "text/html") == 403
    assert await storage.inspect(key) is None
    assert await put(url, PNG) == 200
    stored = await storage.inspect(key)
    assert stored is not None
    assert (stored.size, stored.content_type, stored.head) == (len(PNG), "image/png", PNG[:12])


async def test_copy_read_and_delete(storage: ObjectStorage) -> None:
    source, target = new_key(), new_key()
    assert await storage.copy(source, target) is False
    url = storage.presign_put(source, content_type="image/png", size_bytes=len(PNG), ttl_seconds=60)
    await put(url, PNG)
    assert await storage.copy(source, target) is True
    async with httpx.AsyncClient() as client:
        download = await client.get(storage.presign_get(target, ttl_seconds=60))
        unsigned = await client.get(str(download.url).split("?")[0])
    assert (download.content, unsigned.status_code) == (PNG, 403)
    await storage.delete(target)
    await storage.delete(target)  # deleting nothing is not an error
    assert await storage.inspect(target) is None


async def test_unreachable_storage_is_a_502(settings: Settings) -> None:
    broken = build_storage(settings.model_copy(update={"s3_endpoint_url": "http://localhost:1"}))
    with pytest.raises(ExternalServiceError):
        await broken.inspect(new_key())
