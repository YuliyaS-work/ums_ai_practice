from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ContainerDep, TrainerScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import CoachFilter, CoachSummary, Page

router = APIRouter(prefix="/trainer/coaches", tags=["trainer"])


@router.get(
    "",
    response_model=Page[CoachSummary],
    summary="Own coaches",
    responses=error_responses(401, 403, 422, 429),
)
async def list_coaches(
    params: Annotated[CoachFilter, Query()], container: ContainerDep, scope: TrainerScopeDep
) -> Page[CoachSummary]:
    page = await container.coaches.list_coaches(scope.trainer_id, **params.model_dump())
    return Page[CoachSummary].model_validate(page)
