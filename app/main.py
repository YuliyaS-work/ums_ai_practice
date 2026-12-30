from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app.api.errors import register_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.v1 import health
from app.api.v1.identity import (
    admin_routes,
    approval_routes,
    auth_routes,
    availability_routes,
    coach_routes,
    me_routes,
    parent_routes,
    public_routes,
    trainer_routes,
)
from app.bootstrap import build_container
from app.core.clock import Clock
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.services.ports.email_sender import EmailSender
from app.services.ports.object_storage import ObjectStorage


def api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    router.include_router(health.router)
    router.include_router(auth_routes.router)
    router.include_router(me_routes.router)
    router.include_router(parent_routes.router)
    router.include_router(approval_routes.router)
    router.include_router(availability_routes.router)
    router.include_router(admin_routes.router)
    router.include_router(trainer_routes.router)
    router.include_router(coach_routes.router)
    router.include_router(public_routes.router)
    return router


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    email_sender: EmailSender | None = None,
    storage: ObjectStorage | None = None,
) -> FastAPI:
    """Run with `uvicorn --factory app.main:create_app --no-access-log`."""
    configure_logging()
    container = build_container(settings or get_settings(), clock, email_sender, storage)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await container.aclose()

    app = FastAPI(
        title="Training Platform API",
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(api_router())
    return app
