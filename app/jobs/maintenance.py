from typing import Any

from app.jobs.retry import resilient


@resilient
async def relay_outbox(ctx: dict[str, Any]) -> None:
    await ctx["container"].relay.relay()


@resilient
async def create_audit_partitions(ctx: dict[str, Any]) -> None:
    await ctx["container"].audit_partitions.ensure_upcoming()


@resilient
async def purge_idempotency_keys(ctx: dict[str, Any]) -> None:
    await ctx["container"].idempotency.purge_expired()


@resilient
async def purge_expired_tokens(ctx: dict[str, Any]) -> None:
    await ctx["container"].auth.purge_expired_tokens()


@resilient
async def expire_purchase_approvals(ctx: dict[str, Any]) -> None:
    await ctx["container"].approvals.expire()


@resilient
async def delete_stored_object(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].storage.delete(payload["key"])
