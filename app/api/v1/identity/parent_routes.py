from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import ContainerDep, ParentScope, ParentScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    AddTrainerRequest,
    AvatarUploadRequest,
    ChildLoginOut,
    ChildLoginRequest,
    DependentCreate,
    DependentResponse,
    DependentUpdate,
    Page,
    PageParams,
    TrainerLinkOut,
    UploadConfirmRequest,
    UploadTicket,
)

router = APIRouter(prefix="/me/players", tags=["dependents"])


@router.get(
    "",
    response_model=Page[DependentResponse],
    summary="Own dependents",
    responses=error_responses(401, 403, 422, 429),
)
async def list_dependents(
    params: Annotated[PageParams, Query()], container: ContainerDep, scope: ParentScopeDep
) -> Page[DependentResponse]:
    page = await container.dependents.list_dependents(scope.user_id, **params.model_dump())
    return Page[DependentResponse].model_validate(page)


@router.post(
    "",
    status_code=201,
    response_model=DependentResponse,
    summary="Add a dependent",
    responses=error_responses(401, 403, 404, 409, 422, 429),
)
async def create_dependent(
    payload: DependentCreate,
    container: ContainerDep,
    scope: ParentScopeDep,
    allow_duplicate: bool = False,
) -> DependentResponse:
    view = await container.dependents.create(
        scope.user_id,
        payload.model_dump(exclude={"trainer_ids"}),
        payload.trainer_ids,
        allow_duplicate=allow_duplicate,
    )
    return DependentResponse.model_validate(view)


@router.get(
    "/{profile_id}",
    response_model=DependentResponse,
    summary="One dependent",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def get_dependent(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> DependentResponse:
    return DependentResponse.model_validate(
        await container.dependents.get(scope.user_id, profile_id)
    )


@router.patch(
    "/{profile_id}",
    response_model=DependentResponse,
    summary="Edit a dependent",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def update_dependent(
    profile_id: UUID, payload: DependentUpdate, container: ContainerDep, scope: ParentScopeDep
) -> DependentResponse:
    view = await container.dependents.update(
        scope.user_id, profile_id, payload.model_dump(exclude_unset=True)
    )
    return DependentResponse.model_validate(view)


@router.delete(
    "/{profile_id}",
    status_code=204,
    summary="Remove a dependent",
    responses=error_responses(401, 403, 404, 409, 422, 429),
)
async def remove_dependent(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> None:
    await container.dependents.remove(scope.user_id, profile_id)


@router.post(
    "/{profile_id}/trainers",
    status_code=201,
    response_model=TrainerLinkOut,
    summary="Link a dependent to one of the family's trainers",
    responses={
        200: {"model": TrainerLinkOut, "description": "Already linked"},
        **error_responses(401, 403, 404, 422, 429),
    },
)
async def add_trainer(
    profile_id: UUID,
    payload: AddTrainerRequest,
    response: Response,
    container: ContainerDep,
    scope: ParentScopeDep,
) -> TrainerLinkOut:
    view, created = await container.dependents.add_trainer(
        scope.user_id, profile_id, payload.trainer_id
    )
    if not created:
        response.status_code = 200
    return TrainerLinkOut.model_validate(view)


@router.delete(
    "/{profile_id}/trainers/{trainer_id}",
    status_code=204,
    summary="Unlink a dependent from a trainer",
    responses=error_responses(401, 403, 404, 409, 422, 429),
)
async def remove_trainer(
    profile_id: UUID, trainer_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> None:
    await container.dependents.remove_trainer(scope.user_id, profile_id, trainer_id)


async def limit_child_login(container: ContainerDep, scope: ParentScopeDep) -> ParentScope:
    await container.limiter.check(
        container.settings.child_login_limit, "child-login", str(scope.user_id)
    )
    return scope


@router.put(
    "/{profile_id}/login",
    response_model=ChildLoginOut,
    summary="Create, rename, reset, or reactivate a child login",
    responses=error_responses(401, 403, 404, 409, 422, 429),
)
async def set_child_login(
    profile_id: UUID,
    payload: ChildLoginRequest,
    container: ContainerDep,
    scope: Annotated[ParentScope, Depends(limit_child_login)],
) -> ChildLoginOut:
    view = await container.child_logins.set_login(
        scope.user_id, profile_id, payload.username, payload.password.get_secret_value()
    )
    return ChildLoginOut.model_validate(view)


@router.delete(
    "/{profile_id}/login",
    status_code=204,
    summary="Disable a child login",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def disable_child_login(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> None:
    await container.child_logins.disable(scope.user_id, profile_id)


@router.put(
    "/{profile_id}/avatar",
    response_model=UploadTicket,
    summary="Start an avatar upload for a dependent",
    responses=error_responses(401, 403, 404, 422, 429, 502),
)
async def start_dependent_avatar_upload(
    profile_id: UUID, payload: AvatarUploadRequest, container: ContainerDep, scope: ParentScopeDep
) -> UploadTicket:
    await container.limiter.check(container.settings.upload_limit, "upload", str(scope.user_id))
    await container.dependents.get(scope.user_id, profile_id)  # 404 unless it is theirs
    ticket = await container.avatars.ticket(scope.user_id, **payload.model_dump())
    return UploadTicket.model_validate(ticket)


@router.post(
    "/{profile_id}/avatar/confirm",
    response_model=DependentResponse,
    summary="Finish an avatar upload for a dependent",
    responses=error_responses(401, 403, 404, 422, 429, 502),
)
async def confirm_dependent_avatar(
    profile_id: UUID,
    payload: UploadConfirmRequest,
    container: ContainerDep,
    scope: ParentScopeDep,
) -> DependentResponse:
    await container.avatars.confirm(scope.user_id, payload.key, dependent_id=profile_id)
    return DependentResponse.model_validate(
        await container.dependents.get(scope.user_id, profile_id)
    )
