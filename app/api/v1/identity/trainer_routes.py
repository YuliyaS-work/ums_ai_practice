from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.deps import ContainerDep, TrainerScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    Page,
    ShareLinkCreate,
    ShareLinkFilter,
    ShareLinkResponse,
)

router = APIRouter(prefix="/trainer/share-links", tags=["trainer"])


@router.get(
    "",
    response_model=Page[ShareLinkResponse],
    summary="Own invitations",
    responses=error_responses(401, 403, 422, 429),
)
async def list_share_links(
    params: Annotated[ShareLinkFilter, Query()], container: ContainerDep, scope: TrainerScopeDep
) -> Page[ShareLinkResponse]:
    page = await container.share_links.list_links(scope.trainer_id, **params.model_dump())
    return Page[ShareLinkResponse].model_validate(page)


@router.post(
    "",
    status_code=201,
    response_model=ShareLinkResponse,
    summary="Create an invitation",
    responses=error_responses(401, 403, 422, 429),
)
async def create_share_link(
    payload: ShareLinkCreate, container: ContainerDep, scope: TrainerScopeDep
) -> ShareLinkResponse:
    link = await container.share_links.issue(
        scope.trainer_id, kind=payload.kind, target_email=payload.target_email
    )
    return ShareLinkResponse.model_validate(link)


@router.delete(
    "/{link_id}",
    status_code=204,
    summary="Deactivate an invitation",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def deactivate_share_link(
    link_id: UUID, container: ContainerDep, scope: TrainerScopeDep
) -> None:
    await container.share_links.deactivate(scope.trainer_id, link_id)
