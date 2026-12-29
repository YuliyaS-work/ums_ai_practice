import httpx


async def test_health_reports_ok_and_sets_a_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health", headers={"X-Request-ID": "trace-12345"})
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"] == "trace-12345"


async def test_unknown_path_uses_the_error_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
