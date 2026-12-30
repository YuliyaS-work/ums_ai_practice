"""Delivery is at-least-once: a repeated job sends a second, equally valid link."""

from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.enums import OneTimeTokenKind
from app.jobs.retry import resilient


async def _send(ctx: dict[str, Any], kind: OneTimeTokenKind, payload: dict[str, str]) -> None:
    requested_at = payload.get("requested_at")
    await ctx["container"].mail.send(
        kind,
        UUID(payload["user_id"]),
        requested_at=datetime.fromisoformat(requested_at) if requested_at else None,
    )


@resilient
async def send_trainer_invite(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.TRAINER_SETUP, payload)


@resilient
async def send_password_reset(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.PASSWORD_RESET, payload)


@resilient
async def send_verification_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.EMAIL_VERIFICATION, payload)


@resilient
async def send_welcome_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].notifications.welcome(UUID(payload["user_id"]))


@resilient
async def notify_parent_share_link_blocked(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].notifications.share_link_blocked(
        UUID(payload["player_profile_id"]), UUID(payload["share_link_id"])
    )


@resilient
async def notify_parent_approval_request(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].notifications.approval_requested(UUID(payload["approval_id"]))
