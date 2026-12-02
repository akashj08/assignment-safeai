#!/usr/bin/env sh
# Replace the replicas of the HA stack one at a time.
#
# Two things keep this from dropping requests:
#   1. Only one replica is ever down, and nginx retries the other one on a
#      refused connection (proxy_next_upstream in nginx/nginx.conf).
#   2. uvicorn finishes in-flight requests on SIGTERM before exiting, and
#      stop_grace_period is longer than that window.
#
# Run `make load` in another terminal while this executes to measure it.
#
#   APP_VERSION=2.0.0 ./scripts/rolling_update.sh
set -eu

FILE="${FILE:-compose.ha.yaml}"
COMPOSE="docker compose -f $FILE"
REPLICAS="${REPLICAS:-app-a app-b}"
SETTLE_SECONDS="${SETTLE_SECONDS:-2}"

if [ -z "$($COMPOSE ps -q proxy 2>/dev/null || true)" ]; then
    echo "the HA stack is not running; start it with 'make ha-up' first" >&2
    exit 1
fi

echo "rolling out APP_VERSION=${APP_VERSION:-1.0.0}"
echo

for replica in $REPLICAS; do
    echo "==> replacing $replica"

    # --wait blocks until this replica's health check passes, so the next
    # replica is never taken down while this one is still starting.
    $COMPOSE up -d --no-deps --force-recreate --wait "$replica"

    # The replacement container has a new IP. nginx resolved the old one at
    # config load, so reload it to pick up the new address. Until the reload,
    # retries to the healthy replica cover the gap.
    $COMPOSE exec -T proxy nginx -s reload
    echo "    $replica is healthy and back in rotation"

    sleep "$SETTLE_SECONDS"
done

echo
echo "rollout complete; all replicas replaced one at a time"
