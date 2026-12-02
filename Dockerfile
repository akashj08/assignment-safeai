# syntax=docker/dockerfile:1
#
# Four stages, one image each for dependencies, tests and runtime.
# The runtime image carries no build tools, no test tools and no shell-level
# privileges: it is the venv, the app package, and nothing else.

ARG PYTHON_TAG=3.12-slim-bookworm

# --------------------------------------------------------------------------
FROM python:${PYTHON_TAG} AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH="/opt/venv/bin:${PATH}"

WORKDIR /srv

# --------------------------------------------------------------------------
# Dependencies resolve in their own layer, so editing app code does not
# trigger a reinstall.
FROM base AS deps

COPY requirements.txt ./
RUN python -m venv /opt/venv \
    && pip install -r requirements.txt

# --------------------------------------------------------------------------
# Test image. Same interpreter and same pinned runtime deps as production,
# plus the test-only packages, so tests exercise what actually ships.
FROM deps AS test

COPY requirements-dev.txt ./
RUN pip install -r requirements-dev.txt

COPY pytest.ini ./
COPY app ./app
COPY tests ./tests

CMD ["pytest"]

# --------------------------------------------------------------------------
FROM base AS runtime

# A fixed, non-root UID. Numeric in USER so the platform does not have to
# resolve a name, and so a read-only root filesystem cannot break it.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY --from=deps /opt/venv /opt/venv
COPY app ./app

USER 10001:10001

EXPOSE 8000

# The image declares its own health check so it is correct even when run with
# plain `docker run`. Compose repeats it only to keep the timings visible in
# one place. No curl in a slim image, so this uses the interpreter we ship.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u,sys;sys.exit(0 if u.urlopen('http://127.0.0.1:8000/healthz',timeout=2).status==200 else 1)"]

# Exec form, so uvicorn is PID 1 and receives SIGTERM directly. The graceful
# shutdown window lets in-flight requests finish during a deploy.
CMD ["python", "-m", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--timeout-graceful-shutdown", "20", \
     "--no-server-header", \
     "--log-level", "warning"]
