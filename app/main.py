"""HTTP surface for the text analysis service.

Endpoints
---------
GET  /healthz     liveness: the process is up and can serve
GET  /readyz      readiness: safe to send traffic (fails while draining)
POST /v1/analyze  the actual work
GET  /metrics     Prometheus exposition
GET  /            tiny index so a stranger landing on the port is not lost
"""

from __future__ import annotations

import logging
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Final

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from pydantic import BaseModel, Field

from app import __version__
from app.analyze import analyze
from app.config import settings

# --------------------------------------------------------------------------
# Logging: one JSON-ish line per request on stdout. Container logs are the
# only log sink, which is what `docker compose logs` and any collector expect.
# --------------------------------------------------------------------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)
log: Final = logging.getLogger("app")

REQUEST_ID_HEADER: Final = "x-request-id"

# --------------------------------------------------------------------------
# Metrics. The `path` label uses the route template (/v1/analyze), never the
# raw URL, so a client cannot blow up metric cardinality by varying the path.
# --------------------------------------------------------------------------
REQUESTS: Final = Counter(
    "http_requests_total",
    "HTTP requests by method, route template and status code.",
    ("method", "path", "status"),
)
LATENCY: Final = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ("method", "path"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
IN_FLIGHT: Final = Gauge(
    "http_requests_in_flight",
    "Requests currently being served.",
)
READY: Final = Gauge(
    "app_ready",
    "1 when the instance is accepting traffic, 0 while starting or draining.",
)

_STARTED_AT = time.monotonic()
_ready = False


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Flip readiness on once startup succeeds, and off before shutdown.

    There is no warm-up work to do today, but having the gate in place is
    what lets a load balancer stop sending traffic to this instance during a
    rolling update instead of discovering the failure with a dropped request.
    """
    global _ready
    _ready = True
    READY.set(1)
    log.info(
        "startup complete version=%s instance=%s", settings.version, settings.instance_id
    )
    try:
        yield
    finally:
        _ready = False
        READY.set(0)
        log.info("shutdown: readiness withdrawn, finishing in-flight requests")


app = FastAPI(
    title="SafeAI text analysis service",
    version=__version__,
    summary="A tiny HTTP service, packaged so a stranger can run it.",
    lifespan=lifespan,
)


# --------------------------------------------------------------------------
# Middleware
# --------------------------------------------------------------------------
@app.middleware("http")
async def observe(request: Request, call_next: Any) -> Response:
    """Attach a request ID, record metrics, log the outcome."""
    request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
    started = time.perf_counter()

    IN_FLIGHT.inc()
    try:
        response = await call_next(request)
    except Exception:
        # Never leak an internal error body to the caller; the detail goes to
        # the logs where the request ID ties it back to this exact request.
        IN_FLIGHT.dec()
        duration = time.perf_counter() - started
        route = _route_label(request)
        REQUESTS.labels(request.method, route, "500").inc()
        LATENCY.labels(request.method, route).observe(duration)
        log.exception("request failed request_id=%s route=%s", request_id, route)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"error": "internal_error", "request_id": request_id},
            headers={REQUEST_ID_HEADER: request_id},
        )

    IN_FLIGHT.dec()
    duration = time.perf_counter() - started
    route = _route_label(request)
    REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    LATENCY.labels(request.method, route).observe(duration)

    response.headers[REQUEST_ID_HEADER] = request_id
    response.headers["x-instance-id"] = settings.instance_id
    if route != "/metrics":
        log.info(
            "%s %s -> %d %.1fms request_id=%s",
            request.method,
            route,
            response.status_code,
            duration * 1000,
            request_id,
        )
    return response


def _route_label(request: Request) -> str:
    """Return the matched route template, or a constant for unmatched paths."""
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


@app.exception_handler(RequestValidationError)
async def on_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return a flat, predictable 400 instead of FastAPI's nested 422 body."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "error": "invalid_request",
            "detail": [
                {"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]}
                for e in exc.errors()
            ],
            "request_id": request.headers.get(REQUEST_ID_HEADER, ""),
        },
    )


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------
class AnalyzeRequest(BaseModel):
    """Request body for POST /v1/analyze."""

    model_config = {"extra": "forbid"}

    text: str = Field(
        min_length=1,
        max_length=settings.max_text_chars,
        description="The text to analyse.",
        examples=["the quick brown fox jumps over the lazy dog"],
    )
    top_n: int = Field(
        default=5,
        ge=0,
        le=settings.max_top_n,
        description="How many of the most frequent words to return.",
    )


class WordCountOut(BaseModel):
    word: str
    count: int


class AnalyzeResponse(BaseModel):
    chars: int
    words: int
    unique_words: int
    lines: int
    sha256: str
    top_words: list[WordCountOut]


class HealthResponse(BaseModel):
    status: str
    version: str
    instance: str
    uptime_seconds: float


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
async def index() -> dict[str, Any]:
    return {
        "service": "safeai-text",
        "version": settings.version,
        "endpoints": ["/healthz", "/readyz", "/v1/analyze", "/metrics", "/docs"],
    }


@app.get("/healthz", response_model=HealthResponse, tags=["ops"])
async def healthz() -> HealthResponse:
    """Liveness. Cheap, dependency-free, and never fails on downstream state.

    A liveness probe that checks dependencies turns one broken database into
    every replica being killed at once, so this deliberately checks nothing
    but "this process can still answer".
    """
    return HealthResponse(
        status="ok",
        version=settings.version,
        instance=settings.instance_id,
        uptime_seconds=round(time.monotonic() - _STARTED_AT, 3),
    )


@app.get("/readyz", response_model=HealthResponse, tags=["ops"])
async def readyz(response: Response) -> HealthResponse:
    """Readiness. Returns 503 before startup finishes and while draining."""
    if not _ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(
        status="ok" if _ready else "draining",
        version=settings.version,
        instance=settings.instance_id,
        uptime_seconds=round(time.monotonic() - _STARTED_AT, 3),
    )


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post(
    "/v1/analyze",
    response_model=AnalyzeResponse,
    tags=["analyze"],
    summary="Summarise a block of text.",
)
async def post_analyze(body: AnalyzeRequest) -> AnalyzeResponse:
    result = analyze(body.text, body.top_n)
    return AnalyzeResponse(
        chars=result.chars,
        words=result.words,
        unique_words=result.unique_words,
        lines=result.lines,
        sha256=result.sha256,
        top_words=[WordCountOut(word=w.word, count=w.count) for w in result.top_words],
    )
