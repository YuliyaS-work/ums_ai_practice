"""Every route declares exactly one access rule: `public(...)` or, later, `require(...)`.

`tests/unit/test_route_access.py` enumerates the routes and fails on any that does not.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Request

from app.bootstrap import Container


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


@dataclass(frozen=True)
class AccessRule:
    callers: frozenset[str]  # empty means public


def public(*, limited: bool = True) -> Callable[..., Awaitable[None]]:
    async def allow(container: ContainerDep, request: Request) -> None:
        if limited:
            ip = request.client.host if request.client else "unknown"
            await container.limiter.check(container.settings.default_limit, "public", ip)

    allow.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]
    return allow
