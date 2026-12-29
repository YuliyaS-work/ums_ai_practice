"""Delivery is at-least-once: a repeated job sends a second, equally valid link."""

from typing import Any
from uuid import UUID

from app.core.enums import OneTimeTokenKind
from app.jobs.retry import resilient


async def _send(ctx: dict[str, Any], kind: OneTimeTokenKind, payload: dict[str, str]) -> None:
    await ctx["container"].mail.send(kind, UUID(payload["user_id"]))


@resilient
async def send_trainer_invite(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.TRAINER_SETUP, payload)


@resilient
async def send_password_reset(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.PASSWORD_RESET, payload)


@resilient
async def send_verification_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.EMAIL_VERIFICATION, payload)
