import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import ContainerDep, public
from app.api.errors import error_responses
from app.core.errors import ServiceUnavailableError

router = APIRouter(tags=["health"])
log = structlog.get_logger()


class HealthResponse(BaseModel):
    status: str = "ok"


@router.get(
    "/health",
    response_model=HealthResponse,
    responses=error_responses(503),
    dependencies=[Depends(public(limited=False))],
)
async def health(container: ContainerDep) -> HealthResponse:
    try:
        async with container.db.transaction() as session:
            await session.execute(text("SELECT 1"))
        await container.redis.ping()
    except Exception as err:
        log.error("health_check_failed", error=type(err).__name__)
        raise ServiceUnavailableError() from err
    return HealthResponse()
