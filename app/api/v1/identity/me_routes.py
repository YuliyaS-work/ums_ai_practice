from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import ANYONE, Caller, CoachScopeDep, ContainerDep, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    AvatarUploadRequest,
    CoachProfileOut,
    CoachProfileUpdate,
    MeResponse,
    Page,
    PageParams,
    TrainerContextOut,
    UpdateMeRequest,
    UploadConfirmRequest,
    UploadTicket,
)
from app.repositories.identity_repo import Principal

router = APIRouter(prefix="/me", tags=["me"])

# Not a child: only the parent changes a child's avatar, through /me/players/{id}/avatar.
AvatarOwner = Annotated[
    Principal,
    Depends(require(Caller.SUPER_ADMIN, Caller.TRAINER, Caller.COACH, Caller.PLAYER)),
]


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


@router.put(
    "/avatar",
    response_model=UploadTicket,
    summary="Start an avatar upload",
    responses=error_responses(401, 403, 422, 429, 502),
)
async def start_avatar_upload(
    payload: AvatarUploadRequest, container: ContainerDep, principal: AvatarOwner
) -> UploadTicket:
    await container.limiter.check(container.settings.upload_limit, "upload", str(principal.user_id))
    ticket = await container.avatars.ticket(principal.user_id, **payload.model_dump())
    return UploadTicket.model_validate(ticket)


@router.post(
    "/avatar/confirm",
    response_model=MeResponse,
    summary="Finish an avatar upload",
    responses=error_responses(401, 403, 404, 422, 429, 502),
)
async def confirm_avatar(
    payload: UploadConfirmRequest, container: ContainerDep, principal: AvatarOwner
) -> MeResponse:
    await container.avatars.confirm(principal.user_id, payload.key)
    return MeResponse.model_validate(await container.users.get_me(principal.user_id))


@router.get(
    "/coach-profile",
    response_model=CoachProfileOut,
    summary="Own coach profile",
    responses=error_responses(401, 403, 404, 429),
)
async def get_coach_profile(container: ContainerDep, scope: CoachScopeDep) -> CoachProfileOut:
    view = await container.coaches.own_profile(scope.trainer_id, scope.coach_user_id)
    return CoachProfileOut.model_validate(view)


@router.patch(
    "/coach-profile",
    response_model=CoachProfileOut,
    summary="Edit own coach profile",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def update_coach_profile(
    payload: CoachProfileUpdate, container: ContainerDep, scope: CoachScopeDep
) -> CoachProfileOut:
    view = await container.coaches.update_own(
        scope.trainer_id, scope.coach_user_id, payload.model_dump(exclude_unset=True)
    )
    return CoachProfileOut.model_validate(view)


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
