from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import ANYONE, ContainerDep, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import MeResponse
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
