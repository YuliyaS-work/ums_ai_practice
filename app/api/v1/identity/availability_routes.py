from uuid import UUID

from fastapi import APIRouter

from app.api.deps import ContainerDep, OwnAvailabilityDep, ParentScopeDep, TrainerScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import AvailabilityRequest, AvailabilityResponse
from app.bootstrap import Container
from app.services.availability_service import Subject, Window

router = APIRouter(tags=["availability"])

READ_ERRORS = error_responses(401, 403, 404, 422, 429)


async def _own_subject(container: Container, own: OwnAvailabilityDep) -> Subject:
    if own.coach is not None:
        return await container.availability.coach_subject(
            own.coach.trainer_id, own.coach.coach_user_id
        )
    assert own.player_profile_id  # noqa: S101
    return await container.availability.player_subject(own.player_profile_id)


async def _read(container: Container, subject: Subject) -> AvailabilityResponse:
    return AvailabilityResponse.model_validate(await container.availability.get(subject))


async def _write(
    container: Container, subject: Subject, payload: AvailabilityRequest
) -> AvailabilityResponse:
    windows = [Window(**w.model_dump()) for w in payload.windows]
    return AvailabilityResponse.model_validate(
        await container.availability.replace(subject, windows)
    )


@router.get(
    "/me/availability",
    response_model=AvailabilityResponse,
    summary="Own weekly availability",
    responses=READ_ERRORS,
)
async def get_own(container: ContainerDep, own: OwnAvailabilityDep) -> AvailabilityResponse:
    return await _read(container, await _own_subject(container, own))


@router.put(
    "/me/availability",
    response_model=AvailabilityResponse,
    summary="Replace own weekly availability",
    responses=READ_ERRORS,
)
async def put_own(
    payload: AvailabilityRequest, container: ContainerDep, own: OwnAvailabilityDep
) -> AvailabilityResponse:
    return await _write(container, await _own_subject(container, own), payload)


@router.get(
    "/me/players/{profile_id}/availability",
    response_model=AvailabilityResponse,
    summary="A dependent's weekly availability",
    responses=READ_ERRORS,
)
async def get_dependent(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> AvailabilityResponse:
    subject = await container.availability.dependent_subject(scope.user_id, profile_id)
    return await _read(container, subject)


@router.put(
    "/me/players/{profile_id}/availability",
    response_model=AvailabilityResponse,
    summary="Replace a dependent's weekly availability",
    responses=READ_ERRORS,
)
async def put_dependent(
    profile_id: UUID,
    payload: AvailabilityRequest,
    container: ContainerDep,
    scope: ParentScopeDep,
) -> AvailabilityResponse:
    subject = await container.availability.dependent_subject(scope.user_id, profile_id)
    return await _write(container, subject, payload)


@router.get(
    "/trainer/players/{profile_id}/availability",
    response_model=AvailabilityResponse,
    summary="A player's weekly availability",
    responses=READ_ERRORS,
)
async def get_trainer_player(
    profile_id: UUID, container: ContainerDep, scope: TrainerScopeDep
) -> AvailabilityResponse:
    subject = await container.availability.trainer_player(scope.trainer_id, profile_id)
    return await _read(container, subject)


@router.get(
    "/trainer/coaches/{coach_id}/availability",
    response_model=AvailabilityResponse,
    summary="A coach's weekly availability",
    responses=READ_ERRORS,
)
async def get_trainer_coach(
    coach_id: UUID, container: ContainerDep, scope: TrainerScopeDep
) -> AvailabilityResponse:
    subject = await container.availability.trainer_coach(scope.trainer_id, coach_id)
    return await _read(container, subject)
