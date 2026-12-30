"""Every route declares exactly one access rule: `public(...)` or `require(...)`.

`tests/unit/test_route_access.py` enumerates the routes and fails on any that does not.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.bootstrap import Container
from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, NotFoundError, PermissionDeniedError
from app.repositories.identity_repo import IdentityRepository, Principal
from app.repositories.player_repo import PlayerRepository
from app.services.auth_service import ClientInfo

_bearer = HTTPBearer(auto_error=False)


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


def client_info(request: Request) -> ClientInfo:
    # Behind a proxy this is the proxy's address unless uvicorn trusts it (DEVELOPMENT.md).
    return ClientInfo(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


ClientDep = Annotated[ClientInfo, Depends(client_info)]


class Caller(StrEnum):
    SUPER_ADMIN = "super_admin"
    TRAINER = "trainer"
    COACH = "coach"
    PLAYER = "player"  # adult, including a parent
    CHILD = "child"


ANYONE = tuple(Caller)


def caller_of(principal: Principal) -> Caller:
    if principal.role is Role.PLAYER and principal.is_child:
        return Caller.CHILD
    return Caller(principal.role.value)


@dataclass(frozen=True)
class AccessRule:
    callers: frozenset[Caller]  # empty means public


def public(*, limited: bool = True) -> Callable[..., Awaitable[None]]:
    async def allow(container: ContainerDep, client: ClientDep) -> None:
        if limited:
            await container.limiter.check(
                container.settings.default_limit, "public", client.ip or "unknown"
            )

    allow.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]
    return allow


def require(
    *callers: Caller, allow_password_change: bool = False
) -> Callable[..., Awaitable[Principal]]:
    """`allow_password_change` lets a caller who must still change their password through."""

    async def authorize(
        container: ContainerDep,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Principal:
        if credentials is None:
            raise NotAuthenticatedError()
        principal = await container.auth.authenticate(credentials.credentials)
        await container.limiter.check(
            container.settings.default_limit, "principal", str(principal.user_id)
        )
        if principal.must_change_password and not allow_password_change:
            raise PermissionDeniedError("PASSWORD_CHANGE_REQUIRED", "Change your password first")
        if caller_of(principal) not in callers:
            raise PermissionDeniedError()
        return principal

    authorize.__access__ = AccessRule(frozenset(callers))  # type: ignore[attr-defined]
    return authorize


async def register_access(
    container: ContainerDep,
    client: ClientDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal | None:
    """Public, or a signed-in player or coach. A child passes, to be refused by the service."""
    await container.limiter.check(
        container.settings.register_limit_per_ip,
        "register-ip",
        client.ip or "unknown",
        fail_closed=True,
    )
    if credentials is None:
        return None
    return await require(Caller.PLAYER, Caller.COACH, Caller.CHILD)(container, credentials)


register_access.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]


@dataclass(frozen=True)
class SuperAdminScope:
    """No tenant. Declared per route; there is no global bypass."""

    admin_id: UUID


@dataclass(frozen=True)
class TrainerScope:
    trainer_id: UUID


@dataclass(frozen=True)
class CoachScope:
    trainer_id: UUID
    coach_user_id: UUID


@dataclass(frozen=True)
class PlayerScope:
    trainer_id: UUID
    user_id: UUID
    player_profile_ids: tuple[UUID, ...]


async def super_admin_scope(
    principal: Annotated[Principal, Depends(require(Caller.SUPER_ADMIN))],
) -> SuperAdminScope:
    return SuperAdminScope(principal.user_id)


async def trainer_scope(
    principal: Annotated[Principal, Depends(require(Caller.TRAINER))],
) -> TrainerScope:
    if principal.trainer_id is None:
        raise NotFoundError()
    return TrainerScope(principal.trainer_id)


def coach_scope_of(principal: Principal) -> CoachScope:
    """For coach routes, and for routes that coaches share with others."""
    if not principal.is_email_verified:
        raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
    # Read from the database, so a deactivated coach loses access before the token expires.
    if principal.trainer_id is None:
        raise NotFoundError()
    return CoachScope(principal.trainer_id, principal.user_id)


async def coach_scope(
    principal: Annotated[Principal, Depends(require(Caller.COACH))],
) -> CoachScope:
    return coach_scope_of(principal)


def player_scope(*callers: Caller) -> Callable[..., Awaitable[PlayerScope]]:
    """`?trainer_id=` only selects a tenant. An active link decides whether it is allowed."""

    async def resolve(
        container: ContainerDep,
        principal: Annotated[Principal, Depends(require(*callers))],
        trainer_id: Annotated[UUID, Query()],
    ) -> PlayerScope:
        async with container.db.transaction() as session:
            profile_ids = await IdentityRepository(session).linked_profile_ids(
                trainer_id, principal.user_id, is_child=principal.is_child
            )
        if not profile_ids:
            raise NotFoundError()
        return PlayerScope(trainer_id, principal.user_id, tuple(profile_ids))

    return resolve


SuperAdminScopeDep = Annotated[SuperAdminScope, Depends(super_admin_scope)]
TrainerScopeDep = Annotated[TrainerScope, Depends(trainer_scope)]
CoachScopeDep = Annotated[CoachScope, Depends(coach_scope)]


@dataclass(frozen=True)
class ParentScope:
    """An adult player acting on their own family."""

    user_id: UUID


async def parent_scope(
    principal: Annotated[Principal, Depends(require(Caller.PLAYER))],
) -> ParentScope:
    return ParentScope(principal.user_id)


ParentScopeDep = Annotated[ParentScope, Depends(parent_scope)]


@dataclass(frozen=True)
class ParentTrainerScope:
    """A parent acting on their family within one trainer."""

    user_id: UUID
    trainer_id: UUID


async def parent_trainer_scope(
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(Caller.PLAYER))],
    trainer_id: Annotated[UUID, Query()],
) -> ParentTrainerScope:
    async with container.db.transaction() as session:
        if not await PlayerRepository(session).parent_links(principal.user_id, trainer_id):
            raise NotFoundError()
    return ParentTrainerScope(principal.user_id, trainer_id)


ParentTrainerScopeDep = Annotated[ParentTrainerScope, Depends(parent_trainer_scope)]


@dataclass(frozen=True)
class OwnAvailability:
    """Exactly one of the two is set."""

    coach: CoachScope | None
    player_profile_id: UUID | None


async def own_availability(
    principal: Annotated[Principal, Depends(require(Caller.PLAYER, Caller.CHILD, Caller.COACH))],
) -> OwnAvailability:
    if principal.role is Role.COACH:
        return OwnAvailability(coach_scope_of(principal), None)
    if principal.player_profile_id is None:
        raise NotFoundError()
    return OwnAvailability(None, principal.player_profile_id)


OwnAvailabilityDep = Annotated[OwnAvailability, Depends(own_availability)]
