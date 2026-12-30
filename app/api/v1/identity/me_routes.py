from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import ANYONE, Caller, ContainerDep, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    MeResponse,
    Page,
    PageParams,
    TrainerContextOut,
    UpdateMeRequest,
)
from app.repositories.identity_repo import Principal

router = APIRouter(prefix="/me", tags=["me"])


@router.get(
    "",
    response_model=MeResponse,
    summary="Own account and profile",
    responses=error_responses(401, 429),
)
async def get_me(
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE, allow_password_change=True))],
) -> MeResponse:
    return MeResponse.model_validate(await container.users.get_me(principal.user_id))


@router.patch(
    "",
    response_model=MeResponse,
    summary="Edit own profile",
    responses=error_responses(401, 403, 422, 429),
)
async def update_me(
    payload: UpdateMeRequest,
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE))],
) -> MeResponse:
    view = await container.users.update_me(
        principal.user_id,
        payload.model_dump(exclude_unset=True),
        is_child=principal.is_child,
    )
    return MeResponse.model_validate(view)


@router.get(
    "/contexts",
    response_model=Page[TrainerContextOut],
    summary="Trainers the caller can switch between",
    responses=error_responses(401, 403, 422, 429),
)
async def list_contexts(
    params: Annotated[PageParams, Query()],
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(Caller.PLAYER, Caller.CHILD))],
) -> Page[TrainerContextOut]:
    page = await container.dependents.contexts(
        principal.user_id, is_child=principal.is_child, **params.model_dump()
    )
    return Page[TrainerContextOut].model_validate(page)
