from fastapi import APIRouter, Depends

from app.api.deps import ClientDep, ContainerDep, public
from app.api.errors import error_responses
from app.api.v1.identity.schemas import ShareLinkPreview

router = APIRouter(prefix="/public", tags=["public"])


# `{code:path}` so that every code gets the same 404.
@router.get(
    "/share-links/{code:path}",
    response_model=ShareLinkPreview,
    summary="Who an invitation is from",
    responses=error_responses(404, 429),
    dependencies=[Depends(public())],
)
async def preview_share_link(
    code: str, container: ContainerDep, client: ClientDep
) -> ShareLinkPreview:
    return ShareLinkPreview.model_validate(await container.share_links.preview(code, client))
