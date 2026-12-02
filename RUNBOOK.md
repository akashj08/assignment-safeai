# Runbook

## The one thing I'd alert on

**The share of requests failing with a 5xx, over a 5-minute window.**

```promql
sum(rate(http_requests_total{status=~"5.."}[5m]))
  / sum(rate(http_requests_total[5m]))
  > 0.01
for: 5m
```

Why this one. It is the metric closest to a user being hurt, and it catches a
wide class of causes with a single rule: a crash loop, a bad deploy, a wedged
event loop, a dependency failing underneath. I would rather have one alert that
fires on the symptom than six that fire on causes, because the symptom is what
I would be paged about anyway and the causes are what triage is for.

It also stays quiet for things that are not user-visible. One replica
restarting mid-deploy produces retried requests and no 5xx, so it does not
page. That is correct: nobody should be woken up for a system that healed
itself.

### Why it needs a companion

A ratio goes blind when the service is completely down, because zero requests
means the numerator and denominator are both zero and the rule never fires.
The failure that matters most is the one this alert cannot see. So it needs a
second, dumber rule:

```promql
sum(app_ready) == 0        # no instance is accepting traffic
for: 2m
```

`app_ready` is exported by the service: 1 when serving, 0 while starting or
draining. Together the two rules cover "serving badly" and "not serving".

### What I would deliberately not alert on

| Signal | Why not |
| --- | --- |
| Container restarts | The restart policy is supposed to restart things. Page on restarts and the self-healing becomes a pager source. Worth a dashboard and a slow burn rule, not a page. |
| CPU or memory | A cause, not a symptom. The container is capped at 1 CPU and 256MB; if saturation matters it shows up as latency or 5xx. |
| 4xx rate | The client's problem, not the service's. A sudden spike can mean a bad client release, so it belongs on a dashboard. |
| p99 latency | Useful, but for this service it moves with load and would need a tuned threshold I have no production traffic to pick. I would add it once there was a baseline. |

## When the 5xx alert fires

Triage, roughly two minutes of work:

```sh
make ps                        # is the container running, and healthy?
make health                    # does the service answer for itself?
make logs                      # the failing request logs carry a request ID
docker compose ps -a           # exited recently? what exit code?
docker inspect --format '{{.RestartCount}} {{.State.ExitCode}}' \
  $(docker compose ps -aq app)
```

Read the restart count first. It splits the problem in half.

**Restart count climbing.** The process is dying and being restarted. Exit 137
means it was killed, and with a 256MB limit the first suspect is the memory cap
rather than an operator: check `docker inspect --format '{{.State.OOMKilled}}'`.
Any other non-zero exit code means the application itself failed on startup,
and the logs from the previous boot say why:

```sh
docker compose logs --tail 100 app
```

**Restart count flat, but `unhealthy`.** The process is alive and not serving:
a deadlock or a blocked event loop. This is the case nothing recovers
automatically today (see "What I'd change" in the README), so it needs a hand:

```sh
docker compose restart app
```

**Restart count flat and `healthy`.** The process is fine and the errors are
coming from the work itself. Pull the request ID out of a failing response and
find it in the logs; every request logs its ID, route and status, and every
response carries `x-request-id`, so a user report maps to a log line without
guessing.

## Rolling back a bad deploy

Images are tagged by the version that was rolled out, so a rollback is the same
motion as a deploy, pointed backwards. It replaces one replica at a time and
drops no requests:

```sh
APP_VERSION=<last-good> make rolling-update
```

Verify afterwards, rather than assuming:

```sh
make smoke
curl -s localhost:8080/healthz    # confirm the version field went back
```

## Getting out of trouble fast

```sh
make down && make up    # rebuild and restart from a known state
make verify             # tests, start, black-box checks
make clean              # also removes locally built images
```

Nothing in this stack holds state, so there is no data to lose by restarting
or rebuilding it. That is the main reason recovery is this blunt, and it is a
property worth keeping on purpose: the day the service gains a database, this
page gets considerably longer.
