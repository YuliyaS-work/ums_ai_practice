from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.deps import ANYONE, ClientDep, ContainerDep, public, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    PasswordChangeRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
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


async def limit_reset_request(
    payload: PasswordResetRequest, container: ContainerDep, client: ClientDep
) -> None:
    settings = container.settings
    await container.limiter.check(
        settings.reset_limit_per_ip, "reset-ip", client.ip or "unknown", fail_closed=True
    )
    await container.limiter.check(
        settings.reset_limit_per_identifier,
        "reset-id",
        payload.identifier.lower(),
        fail_closed=True,
    )


async def limit_token_use(container: ContainerDep, client: ClientDep) -> None:
    await container.limiter.check(
        container.settings.token_use_limit_per_ip,
        "one-time-token-ip",
        client.ip or "unknown",
        fail_closed=True,
    )


_password_changer = require(*ANYONE, allow_password_change=True)


async def limit_password_change(
    principal: Annotated[Principal, Depends(_password_changer)], container: ContainerDep
) -> Principal:
    await container.limiter.check(
        container.settings.password_change_limit, "password-change", str(principal.user_id)
    )
    return principal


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


@router.post(
    "/password-reset/request",
    status_code=202,
    response_class=Response,  # no body at all, not `null`
    summary="Email a password reset link, if the account has one to send to",
    responses=error_responses(422, 429, 503),
    dependencies=[Depends(public(limited=False)), Depends(limit_reset_request)],
)
async def request_password_reset(
    payload: PasswordResetRequest, container: ContainerDep
) -> Response:
    await container.recovery.request_password_reset(payload.identifier)
    return Response(status_code=202)


@router.post(
    "/password-reset/confirm",
    status_code=204,
    summary="Set a new password with a reset or trainer setup link",
    responses=error_responses(422, 429, 503),
    dependencies=[Depends(public(limited=False)), Depends(limit_token_use)],
)
async def confirm_password_reset(
    payload: PasswordResetConfirm, container: ContainerDep, client: ClientDep
) -> None:
    await container.recovery.confirm_password_reset(
        payload.token, payload.new_password.get_secret_value(), client
    )


@router.post(
    "/password-change",
    response_model=TokenPair,
    summary="Change the password and end the other sessions",
    responses=error_responses(401, 422, 429),
)
async def change_password(
    payload: PasswordChangeRequest,
    container: ContainerDep,
    client: ClientDep,
    principal: Annotated[Principal, Depends(limit_password_change)],
) -> TokenPair:
    return TokenPair.model_validate(
        await container.auth.change_password(
            principal.user_id,
            payload.current_password.get_secret_value(),
            payload.new_password.get_secret_value(),
            client,
        )
    )
