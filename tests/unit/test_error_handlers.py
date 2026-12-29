"""Every failure leaves through the one error envelope, without echoing what was submitted."""

import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError
from app.main import create_app

SECRET = "s3cr3t-value"


class Signup(BaseModel):
    password: str = Field(min_length=64)
    age: int


async def signup(body: Signup, page: int = 1) -> None:
    return None


async def conflict() -> None:
    raise ConflictError(
        "SEAT_TAKEN", "Seat is taken", details={"seat": 4}, headers={"Retry-After": "7"}
    )


async def bare_app_error() -> None:
    raise AppError()


async def teapot() -> None:
    raise HTTPException(418, "Short and stout", headers={"X-Reason": "tea"})


async def boom() -> None:
    raise RuntimeError(SECRET)


async def broken_stream() -> StreamingResponse:
    async def body() -> AsyncIterator[bytes]:
        yield b"partial"
        raise RuntimeError("mid-stream")

    return StreamingResponse(body())


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    app = create_app(get_settings())
    app.add_api_route("/signup", signup, methods=["POST"])
    for endpoint in (conflict, bare_app_error, teapot, boom, broken_stream):
        app.add_api_route(f"/{endpoint.__name__}", endpoint)
    yield app
    await app.state.container.aclose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, object]]:
    records = [json.loads(r.getMessage()) for r in caplog.records if r.name.startswith("app.")]
    return [record for record in records if record["event"] == name]


async def test_app_error_keeps_its_code_details_and_headers(client: httpx.AsyncClient) -> None:
    response = await client.get("/conflict")

    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "SEAT_TAKEN", "message": "Seat is taken", "details": {"seat": 4}}
    }
    assert response.headers["Retry-After"] == "7"


async def test_app_error_without_arguments_uses_the_defaults(client: httpx.AsyncClient) -> None:
    response = await client.get("/bare_app_error")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "INTERNAL_ERROR", "message": "Internal server error", "details": {}}
    }


async def test_validation_error_names_each_field_and_echoes_no_value(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/signup?page=not-a-page", json={"password": SECRET, "age": "not-a-number"}
    )

    error = response.json()["error"]
    assert response.status_code == 422
    assert (error["code"], error["message"]) == ("VALIDATION_ERROR", "Validation failed")
    assert {field["field"] for field in error["details"]["fields"]} == {"password", "age", "page"}
    assert all(set(field) == {"field", "message"} for field in error["details"]["fields"])
    for submitted in (SECRET, "not-a-number", "not-a-page"):
        assert submitted not in response.text


async def test_malformed_json_is_a_validation_error_without_the_body(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/signup",
        content=f'{{"password": "{SECRET}",',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert SECRET not in response.text


async def test_wrong_method_keeps_the_allow_header(client: httpx.AsyncClient) -> None:
    response = await client.delete("/conflict")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert "GET" in response.headers["Allow"].split(", ")


async def test_other_http_errors_keep_status_message_and_headers(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/teapot")

    assert response.status_code == 418
    assert response.json() == {
        "error": {"code": "HTTP_ERROR", "message": "Short and stout", "details": {}}
    }
    assert response.headers["X-Reason"] == "tea"


async def test_unhandled_error_hides_the_exception_from_the_caller(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    response = await client.get("/boom", headers={"X-Request-ID": "bad id!"})

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "INTERNAL_ERROR", "message": "Internal server error", "details": {}}
    }
    assert SECRET not in response.text
    # An unsafe supplied id is replaced, and the replacement ties the response to the log.
    request_id = response.headers["X-Request-ID"]
    assert request_id != "bad id!"
    (logged,) = events(caplog, "unhandled_error")
    assert logged["request_id"] == request_id
    assert "RuntimeError" in str(logged["exception"])
    assert [r["status"] for r in events(caplog, "request")] == [500]


async def test_error_after_the_response_started_is_logged_and_reraised(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    # Too late for an envelope: the server has to see the exception and drop the connection.
    with pytest.raises(RuntimeError, match="mid-stream"):
        await client.get("/broken_stream")

    assert len(events(caplog, "unhandled_error")) == 1
    assert [r["status"] for r in events(caplog, "request")] == [200]
