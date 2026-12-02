# SafeAI text service

A small HTTP service, packaged so that a stranger with Docker can run it.

## Run it

```sh
make up
```

That builds the image and waits until the container reports healthy. The
service is then on <http://localhost:8080>.

## Tell that it's healthy

```sh
curl localhost:8080/healthz      # {"status":"ok", ...}
make health                      # container state + the service's own answer
make smoke                       # 14 black-box checks against the running service
```

`make up` already waits for the health check, so if it returns without an
error the service is up. `make ps` shows `(healthy)` next to the container.

Nothing else is needed on the host: no Python, no virtualenv, not even curl.
Every command runs in a container, so the only requirements are **Docker and
make**. If port 8080 is taken, use `HOST_PORT=9000 make up`.

## What it does

| Endpoint | Purpose |
| --- | --- |
| `GET /healthz` | Liveness. Cheap, no dependencies. |
| `GET /readyz` | Readiness. 503 while starting or draining. |
| `POST /v1/analyze` | The work: summarise a block of text. |
| `GET /metrics` | Prometheus metrics. |
| `GET /docs` | Generated OpenAPI docs. |

```sh
curl -s localhost:8080/v1/analyze \
  -H 'content-type: application/json' \
  -d '{"text":"the cat the hat","top_n":2}'
```

```json
{
  "chars": 15, "words": 4, "unique_words": 3, "lines": 1,
  "sha256": "e1e4e40c3ac6ea0ecb91580d15354a4b155a64d4d5a6d6071628cd7ef1671cde",
  "top_words": [{"word": "the", "count": 2}, {"word": "cat", "count": 1}]
}
```

Bad input gets a flat `400` with a machine-readable body, not a stack trace.
Text is capped at 10,000 characters and unknown JSON fields are rejected.

## Tests

```sh
make test     # 23 unit and API tests, in a container
make verify   # tests, then start, then black-box checks
```

`make test` builds the `test` stage of the same Dockerfile, so tests run on the
same interpreter and the same pinned dependencies that ship in the runtime
image. `tests/test_analyze.py` covers the counting and hashing logic directly;
`tests/test_api.py` drives the real ASGI app for routing, validation, readiness
and metrics.

## It comes back by itself

```sh
make chaos
```

This SIGKILLs the service and waits for it to return. Measured on my laptop:

```
before    restarts=3  started=2026-12-02T09:42:57Z
==> SIGKILL (no cleanup, no graceful shutdown)
after     restarts=4  started=2026-12-02T09:43:38Z
recovered by itself in 6s, restart count 3 -> 4
```

Two things make that work: `restart: unless-stopped` restarts the container
after a crash or a host reboot but leaves it alone once an operator has
deliberately stopped it, and the `HEALTHCHECK` is what `--wait` and `make ps`
read to decide the service is actually serving rather than merely running.

One thing I learned while checking this, which is worth knowing: **`docker
kill` does not test crash recovery.** Docker records a kill or stop issued
through its own API as an operator action and will not restart the container,
whatever the restart policy says. I measured exit 137 with `RestartCount` stuck
at 0, including under `restart: on-failure`. Killing PID 1 from inside the
container does not work either, because the kernel drops signals sent to PID 1
from within its own namespace. So `make chaos` sends SIGKILL from the host's
PID namespace, which is a crash Docker will act on. The script explains this
inline.

## Stretch: an update that drops no requests

An nginx proxy in front of two replicas, replaced one at a time.

```sh
make ha-up                              # nginx + 2 replicas on :8080
make load                               # in one terminal
APP_VERSION=2.0.0 make rolling-update   # in another
```

Measured result, replacing both replicas while traffic was flowing:

```
requests      124132 in 50.0s (2481/s)
succeeded     124132
failed        0
latency       p50 2.0ms  p99 36.3ms
by replica    {'app-a': 63793, 'app-b': 60339}
```

Zero dropped requests comes from three things working together, not from the
proxy alone:

1. Only one replica is ever down at a time; `--wait` blocks until the new one
   passes its health check before the next is touched.
2. uvicorn gets SIGTERM, stops accepting, and finishes in-flight requests
   inside a 20s window. `stop_grace_period: 25s` is deliberately longer, so
   Docker never escalates to SIGKILL mid-request.
3. nginx retries the other replica on a refused connection. This matters
   because nginx resolves upstream names once at config load, so a recreated
   container's new IP is stale until the script reloads nginx. The retry
   covers that gap; the reload closes it.

`POST` retries are enabled (`non_idempotent`) and that is only safe because
`/v1/analyze` is pure: it reads the body, computes a summary, and stores
nothing. That flag must not be copied to an endpoint that writes.

## Operations

See [RUNBOOK.md](RUNBOOK.md) for the one alert I would set up and why, plus
what to do when it fires.

## What I'd change

**The gap I'd close first: nothing restarts a container that is unhealthy but
still running.** Docker's restart policy reacts to a process exiting. It does
not read the `HEALTHCHECK`, so a process that is alive but wedged (deadlock,
exhausted event loop) stays in rotation, marked `unhealthy`, serving nothing,
forever. `make chaos` passes because SIGKILL is the easy failure mode. The
harder one is not covered.

The honest fix is an orchestrator that acts on probes rather than exit codes:
Kubernetes restarts a container when its liveness probe fails, which is exactly
the missing behaviour, and `/healthz` and `/readyz` are already shaped for it.
A Compose-only stopgap is a watchdog sidecar that polls the Docker socket and
restarts unhealthy containers, but that means handing a container access to the
Docker socket, which is a larger security concession than the problem deserves
on a laptop. I would rather move the stack to kind than paper over it.

Smaller things, in order: the image is 283MB and mostly interpreter, so a
distroless or Alpine base would cut it a long way; metrics are per-replica with
no scraper in the stack, so `make load` numbers come from the load generator
rather than from the service's own histogram; and the version pins in
`requirements.txt` are hand-maintained with no hash pinning, which I would
replace with a proper lockfile before this went anywhere real.

## Where I stopped

The core is done and verified: one command to start, a health check, proven
crash recovery, 23 tests plus 14 black-box checks, and the README above.

Of the stretches I did the zero-downtime update and the runbook. I did not do
the kind/Minikube or Terraform variants. I had the compose stack doing what I
wanted and preferred to spend the remaining time proving the update actually
drops nothing, with a number behind it, over standing up a second deployment
path I would not have had time to test as carefully.

## Layout

```
app/analyze.py        counting and hashing, no HTTP concerns
app/main.py           routes, validation, metrics, request IDs
app/config.py         environment configuration, all defaulted
tests/                unit and API tests
scripts/smoke.py      black-box checks      (runs in a container)
scripts/load.py       load generator        (runs in a container)
scripts/chaos.sh      crash recovery proof
scripts/rolling_update.sh
compose.yaml          the single-node stack: make up
compose.ha.yaml       the two-replica stack: make ha-up
Dockerfile            deps / test / runtime stages
```

Run `make` with no arguments for the full list of targets.

## Notes on the container

Non-root (uid 10001), read-only root filesystem with a 16MB tmpfs for `/tmp`,
all capabilities dropped, `no-new-privileges`, capped at 1 CPU and 256MB, and
log rotation set so an unattended demo cannot fill a disk. The runtime image
contains the virtualenv and the `app` package: no build tools, no test
dependencies, no shell utilities beyond the base image's own.
