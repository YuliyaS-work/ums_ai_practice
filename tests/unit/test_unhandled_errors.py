"""An unexpected exception keeps its request id, in the log and in the response."""

import json
import logging
from collections.abc import Awaitable, Callable

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import get_settings
from app.main import create_app

VICTIM = "victim@example.com"


class Seats(BaseModel):
    count: int


async def validate_inside_the_route() -> None:
    Seats.model_validate({"count": VICTIM})


async def return_the_wrong_shape() -> dict[str, str]:
    return {"count": VICTIM}


async def test_an_unhandled_error_keeps_its_request_id(caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(get_settings())

    async def boom() -> None:
        raise RuntimeError("kaput")

    app.add_api_route("/boom", boom)
    caplog.set_level(logging.INFO)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom", headers={"X-Request-ID": "trace-12345"})
    await app.state.container.aclose()

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert response.headers.get("X-Request-ID") == "trace-12345"
    records = [json.loads(r.getMessage()) for r in caplog.records if r.name.startswith("app.")]
    errors = [r for r in records if r["event"] == "unhandled_error"]
    assert [r.get("request_id") for r in errors] == ["trace-12345"]


@pytest.mark.parametrize(
    ("route", "response_model", "error_type"),
    [
        (validate_inside_the_route, None, "pydantic_core._pydantic_core.ValidationError"),
        (return_the_wrong_shape, Seats, "fastapi.exceptions.ResponseValidationError"),
    ],
    ids=["model_validate", "response_model"],
)
async def test_a_validation_error_is_logged_without_the_rejected_value(
    caplog: pytest.LogCaptureFixture,
    route: Callable[[], Awaitable[object]],
    response_model: type[BaseModel] | None,
    error_type: str,
) -> None:
    app = create_app(get_settings())
    app.add_api_route("/invalid", route, response_model=response_model)
    caplog.set_level(logging.INFO)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/invalid")
    await app.state.container.aclose()

    assert response.status_code == 500
    assert VICTIM not in caplog.text
    assert "unhandled_error" in caplog.text
    assert error_type in caplog.text
