"""The only module that imports boto3. Every call that may reach the network runs in a thread."""

import asyncio
from collections.abc import Callable
from typing import Any

import boto3
import structlog
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import ExternalServiceError
from app.services.ports.object_storage import StoredObject

MISSING = frozenset({"404", "NoSuchKey", "NotFound"})
log = structlog.get_logger()


class S3Storage:
    def __init__(
        self,
        bucket: str,
        *,
        region: str,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
    ) -> None:
        self._bucket = bucket
        session = boto3.session.Session(
            aws_access_key_id=access_key, aws_secret_access_key=secret_key
        )
        # A client built without credentials never finds them later, so refuse to start.
        if session.get_credentials() is None:
            raise RuntimeError(
                "No object storage credentials: set UMS_S3_ACCESS_KEY and UMS_S3_SECRET_KEY, "
                "or provide an instance role"
            )
        self._client = session.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if endpoint_url else "auto"},
                connect_timeout=3,
                read_timeout=10,
                retries={"total_max_attempts": 2},
                # Otherwise newer boto3 signs a checksum that a plain client PUT cannot send.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    async def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str:
        params = {
            "Bucket": self._bucket,
            "Key": key,
            "ContentType": content_type,
            "ContentLength": size_bytes,
        }
        return await self._call(self._sign, "put_object", params, ttl_seconds)

    async def presign_get(self, key: str, *, ttl_seconds: int) -> str:
        params = {"Bucket": self._bucket, "Key": key}
        return await self._call(self._sign, "get_object", params, ttl_seconds)

    async def inspect(self, key: str) -> StoredObject | None:
        return await self._call(self._inspect, key)

    async def copy(self, source: str, target: str) -> bool:
        return await self._call(self._copy, source, target)

    async def delete(self, key: str) -> None:
        await self._call(self._delete, key)

    async def _call[T](self, function: Callable[..., T], *args: object) -> T:
        try:
            return await asyncio.to_thread(function, *args)
        except (BotoCoreError, ClientError) as err:
            # The type only: provider errors can quote the signed URL and key.
            log.error("storage_failed", error=type(err).__name__)
            raise ExternalServiceError(
                "STORAGE_UNAVAILABLE", "File storage is unavailable"
            ) from None

    def _sign(self, operation: str, params: dict[str, object], ttl_seconds: int) -> str:
        # In a thread too: expiring role credentials are renewed inside this call.
        return str(
            self._client.generate_presigned_url(operation, Params=params, ExpiresIn=ttl_seconds)
        )

    def _inspect(self, key: str) -> StoredObject | None:
        try:
            meta: dict[str, Any] = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as err:
            if err.response["Error"]["Code"] in MISSING:
                return None
            raise
        size = int(meta["ContentLength"])
        head = b""
        if size:  # a range on an empty object is an error
            part = self._client.get_object(Bucket=self._bucket, Key=key, Range="bytes=0-11")
            head = part["Body"].read()
        return StoredObject(size, str(meta.get("ContentType", "")), head)

    def _copy(self, source: str, target: str) -> bool:
        try:
            self._client.copy_object(
                Bucket=self._bucket,
                Key=target,
                CopySource={"Bucket": self._bucket, "Key": source},
            )
        except ClientError as err:
            if err.response["Error"]["Code"] in MISSING:
                return False
            raise
        return True

    def _delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)
