"""API tests driven through the ASGI app, so routing and validation are real."""

from __future__ import annotations

from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture()
def client() -> Iterator[TestClient]:
    """A client that runs the lifespan, so the instance reports itself ready."""
    with TestClient(main.app) as c:
        yield c


def test_healthz_is_ok(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["uptime_seconds"] >= 0
    assert body["version"]


def test_readyz_is_ok_once_started(client: TestClient) -> None:
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readyz_reports_503_while_draining(client: TestClient) -> None:
    """A draining instance must fail readiness so a proxy stops sending work."""
    main._ready = False
    try:
        response = client.get("/readyz")
    finally:
        main._ready = True

    assert response.status_code == 503
    assert response.json()["status"] == "draining"


def test_every_response_carries_a_request_id(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.headers["x-request-id"]


def test_caller_supplied_request_id_is_echoed_back(client: TestClient) -> None:
    response = client.get("/healthz", headers={"x-request-id": "trace-me"})

    assert response.headers["x-request-id"] == "trace-me"


def test_analyze_happy_path(client: TestClient) -> None:
    response = client.post(
        "/v1/analyze", json={"text": "the cat the hat", "top_n": 2}
    )

    assert response.status_code == 200
    assert response.json() == {
        "chars": 15,
        "words": 4,
        "unique_words": 3,
        "lines": 1,
        "sha256": response.json()["sha256"],
        "top_words": [{"word": "the", "count": 2}, {"word": "cat", "count": 1}],
    }


def test_analyze_defaults_top_n_when_omitted(client: TestClient) -> None:
    response = client.post("/v1/analyze", json={"text": "a b c d e f g"})

    assert response.status_code == 200
    assert len(response.json()["top_words"]) == 5


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({}, "text is required"),
        ({"text": ""}, "text must not be empty"),
        ({"text": "ok", "top_n": -1}, "top_n must not be negative"),
        ({"text": "ok", "top_n": 999}, "top_n is capped"),
        ({"text": "ok", "surprise": 1}, "unknown fields are rejected"),
    ],
)
def test_analyze_rejects_bad_input_with_400(
    client: TestClient, payload: dict[str, object], reason: str
) -> None:
    response = client.post("/v1/analyze", json=payload)

    assert response.status_code == 400, reason
    assert response.json()["error"] == "invalid_request"


def test_analyze_rejects_oversized_text(client: TestClient) -> None:
    oversized = "x" * (main.settings.max_text_chars + 1)

    response = client.post("/v1/analyze", json={"text": oversized})

    assert response.status_code == 400


def test_metrics_endpoint_exposes_request_counter(client: TestClient) -> None:
    client.get("/healthz")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "http_requests_total" in response.text
    # The route template is the label, never the raw path, so that a client
    # cannot create unbounded metric series.
    assert 'path="/healthz"' in response.text


def test_unknown_path_returns_404(client: TestClient) -> None:
    assert client.get("/nope").status_code == 404
