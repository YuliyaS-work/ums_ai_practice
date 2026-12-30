"""Guards tenancy: every route states who may call it (architecture section 6)."""

from collections.abc import Iterator

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from app.api.deps import AccessRule, Caller, trainer_scope
from app.main import api_router


def walk(dependant: Dependant) -> Iterator[Dependant]:
    for child in dependant.dependencies:
        yield child
        yield from walk(child)


def routes() -> list[RouteContext]:
    # Included routers are not flattened into `.routes`, so walk the effective route contexts.
    return [
        context
        for context in iter_route_contexts(api_router().routes)
        if isinstance(context.original_route, APIRoute)
    ]


def rules(route: RouteContext) -> list[AccessRule]:
    return [
        rule
        for node in walk(route.dependant)
        if (rule := getattr(node.call, "__access__", None)) is not None
    ]


def test_every_route_is_enumerated() -> None:
    paths = {route.path for route in routes()}
    assert {"/api/v1/health", "/api/v1/auth/login", "/api/v1/me"} <= paths


def test_every_route_declares_exactly_one_access_rule() -> None:
    wrong = [route.path for route in routes() if len(rules(route)) != 1]
    assert wrong == []


def test_admin_routes_are_super_admin_only_and_nothing_else_is() -> None:
    for route in routes():
        only_admin = rules(route)[0].callers == {Caller.SUPER_ADMIN}
        assert only_admin == str(route.path).startswith("/api/v1/admin"), route.path


def test_trainer_routes_take_their_tenant_from_the_trainer_scope() -> None:
    for route in routes():
        if str(route.path).startswith("/api/v1/trainer"):
            assert any(node.call is trainer_scope for node in walk(route.dependant)), route.path


def test_parent_routes_are_closed_to_children() -> None:
    for route in routes():
        if str(route.path).startswith(("/api/v1/me/players", "/api/v1/me/approvals")):
            assert rules(route)[0].callers == {Caller.PLAYER}, route.path
