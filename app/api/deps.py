"""Every route declares exactly one access rule: `public(...)` or `require(...)`.

`tests/unit/test_route_access.py` enumerates the routes and fails on any that does not.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.bootstrap import Container
from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, PermissionDeniedError
from app.repositories.identity_repo import Principal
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
