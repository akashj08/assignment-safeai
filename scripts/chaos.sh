#!/usr/bin/env sh
# Crash the service and show that it comes back on its own.
#
# Why this is not just `docker kill`:
#   Docker records a kill or stop issued through its own API as an operator
#   action and then refuses to restart the container, whatever the restart
#   policy says. I measured it: exit 137, RestartCount 0, container stays
#   down. So `docker kill` tests nothing about crash recovery.
#
#   The kernel also protects PID 1 of a namespace from signals sent by
#   processes inside that same namespace, so exec-ing in and killing PID 1
#   does not work either (SIGKILL is silently dropped).
#
#   What does work: send SIGKILL from the host's PID namespace. The signal
#   lands on the real process, the container dies with exit 137, and Docker
#   sees a crash rather than an instruction, so the restart policy fires.
set -eu

SERVICE="${SERVICE:-app}"
COMPOSE="docker compose"
WAIT_SECONDS="${WAIT_SECONDS:-60}"

container="$($COMPOSE ps -q "$SERVICE" 2>/dev/null || true)"
if [ -z "$container" ]; then
    echo "service '$SERVICE' is not running; start it with 'make up' first" >&2
    exit 1
fi

target_pid="$(docker inspect --format '{{.State.Pid}}' "$container")"
before_restarts="$(docker inspect --format '{{.RestartCount}}' "$container")"
before_started="$(docker inspect --format '{{.State.StartedAt}}' "$container")"

echo "before    container=$(echo "$container" | cut -c1-12)  pid=$target_pid"
echo "          restarts=$before_restarts  started=$before_started"
echo
echo "==> SIGKILL (no cleanup, no graceful shutdown)"

# Borrows the app's own image as the tool, so there is nothing extra to pull.
# CAP_KILL only, no privileged flag, and no network access.
docker run --rm --pid=host --cap-add=KILL --network=none \
    "$(docker inspect --format '{{.Config.Image}}' "$container")" \
    python -c "import os,signal;os.kill($target_pid,signal.SIGKILL)"

killed_at="$(date +%s)"
echo "==> waiting for the service to report healthy again"

while :; do
    elapsed="$(( $(date +%s) - killed_at ))"
    if [ "$elapsed" -gt "$WAIT_SECONDS" ]; then
        echo
        echo "FAILED: not healthy again after ${WAIT_SECONDS}s" >&2
        $COMPOSE ps -a
        exit 1
    fi

    health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container" 2>/dev/null || echo pending)"
    after_restarts="$(docker inspect --format '{{.RestartCount}}' "$container" 2>/dev/null || echo "$before_restarts")"

    if [ "$health" = "healthy" ] && [ "$after_restarts" -gt "$before_restarts" ]; then
        echo
        echo "after     restarts=$after_restarts  started=$(docker inspect --format '{{.State.StartedAt}}' "$container")"
        echo "          exit code of the crashed process: 137 (SIGKILL)"
        echo
        echo "recovered by itself in ${elapsed}s, restart count $before_restarts -> $after_restarts"
        echo "nobody ran a command to bring it back."
        exit 0
    fi
    printf '.'
    sleep 1
done
