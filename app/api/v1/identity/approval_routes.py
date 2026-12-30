from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query

from app.api.deps import ContainerDep, ParentTrainerScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import ApprovalResponse, DenyRequest, Page
from app.services.idempotency import StoredResponse

router = APIRouter(prefix="/me/approvals", tags=["approvals"])


@router.get(
    "",
    response_model=Page[ApprovalResponse],
    summary="Pending purchase requests",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def list_approvals(
    container: ContainerDep,
    scope: ParentTrainerScopeDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Page[ApprovalResponse]:
    # Not `PageParams`: it refuses other query parameters, and `trainer_id` is one.
    page = await container.approvals.list_pending(
        scope.user_id, scope.trainer_id, cursor=cursor, limit=limit
    )
    return Page[ApprovalResponse].model_validate(page)


@router.post(
    "/{approval_id}/approve",
    response_model=ApprovalResponse,
    summary="Approve a purchase",
    responses=error_responses(401, 402, 403, 404, 409, 422, 429, 502, 503),
)
async def approve(
    approval_id: UUID,
    container: ContainerDep,
    scope: ParentTrainerScopeDep,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=200)],
) -> ApprovalResponse:
    async def operation() -> StoredResponse:
        view = await container.approvals.approve(scope.user_id, scope.trainer_id, approval_id)
        return StoredResponse(200, ApprovalResponse.model_validate(view).model_dump(mode="json"))

    stored = await container.idempotency.run(
        key=idempotency_key,
        principal_id=scope.user_id,
        endpoint="approve_approval",
        request={"approval_id": approval_id, "trainer_id": scope.trainer_id},
        operation=operation,
    )
    return ApprovalResponse.model_validate(stored.body)


@router.post(
    "/{approval_id}/deny",
    response_model=ApprovalResponse,
    summary="Deny a purchase",
    responses=error_responses(401, 403, 404, 409, 422, 429),
)
async def deny(
    approval_id: UUID,
    payload: DenyRequest,
    container: ContainerDep,
    scope: ParentTrainerScopeDep,
) -> ApprovalResponse:
    view = await container.approvals.deny(
        scope.user_id, scope.trainer_id, approval_id, payload.parent_note
    )
    return ApprovalResponse.model_validate(view)
