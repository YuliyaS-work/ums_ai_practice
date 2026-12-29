from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import ANYONE, ClientDep, ContainerDep, public, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RefreshRequest,
    TokenPair,
)
from app.repositories.identity_repo import Principal

router = APIRouter(prefix="/auth", tags=["auth"])


async def limit_login(payload: LoginRequest, container: ContainerDep, client: ClientDep) -> None:
    settings = container.settings
    await container.limiter.check(
        settings.login_limit_per_ip, "login-ip", client.ip or "unknown", fail_closed=True
    )
    await container.limiter.check(
        settings.login_limit_per_identifier,
        "login-id",
        payload.identifier.lower(),
        fail_closed=True,
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    summary="Sign in with email or username",
    responses=error_responses(401, 422, 429, 503),
    dependencies=[Depends(public(limited=False)), Depends(limit_login)],
)
async def login(payload: LoginRequest, container: ContainerDep, client: ClientDep) -> AuthResponse:
    result = await container.auth.login(
        payload.identifier, payload.password.get_secret_value(), client
    )
    me = await container.users.get_me(result.user_id)
    return AuthResponse(
        tokens=TokenPair.model_validate(result.tokens), user=MeResponse.model_validate(me)
    )


@router.post(
    "/refresh",
    response_model=TokenPair,
    summary="Rotate the refresh token",
    responses=error_responses(401, 422, 429),
    dependencies=[Depends(public())],
)
async def refresh(payload: RefreshRequest, container: ContainerDep, client: ClientDep) -> TokenPair:
    return TokenPair.model_validate(await container.auth.refresh(payload.refresh_token, client))


@router.post(
    "/logout",
    status_code=204,
    summary="Revoke the refresh token family",
    responses=error_responses(401, 422, 429),
)
async def logout(
    payload: RefreshRequest,
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE, allow_password_change=True))],
) -> None:
    await container.auth.logout(principal.user_id, payload.refresh_token)
