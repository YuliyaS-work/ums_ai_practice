from typing import Any

from app.jobs.retry import resilient


@resilient
async def relay_outbox(ctx: dict[str, Any]) -> None:
    await ctx["container"].relay.relay()


@resilient
async def purge_idempotency_keys(ctx: dict[str, Any]) -> None:
    await ctx["container"].idempotency.purge_expired()
