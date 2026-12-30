from fastapi import APIRouter

from app.api.deps import ContainerDep, SuperAdminScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import TrainerProvisionRequest, TrainerProvisionResponse

router = APIRouter(prefix="/admin/users", tags=["admin-users"])


@router.post(
    "/trainers",
    status_code=201,
    response_model=TrainerProvisionResponse,
    summary="Create a trainer account and send the setup link",
    responses=error_responses(401, 403, 409, 422, 429),
)
async def provision_trainer(
    payload: TrainerProvisionRequest, container: ContainerDep, scope: SuperAdminScopeDep
) -> TrainerProvisionResponse:
    view = await container.users.provision_trainer(scope.admin_id, **payload.model_dump())
    return TrainerProvisionResponse.model_validate(view)
