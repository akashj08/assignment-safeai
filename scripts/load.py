#!/usr/bin/env python3
"""Closed-loop load generator, used to prove an update drops no requests.

Standard library only, run inside a container. Counts every response by
status, records which replica answered, and exits non-zero if a single
request failed.

    python load.py http://proxy:8080 --seconds 30 --concurrency 8
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
import threading
import time
import urllib.error
import urllib.request

PAYLOAD = json.dumps({"text": "the quick brown fox jumps over the lazy dog"}).encode()


class Tally:
    """Thread-safe counters for the run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.statuses: collections.Counter[str] = collections.Counter()
        self.instances: collections.Counter[str] = collections.Counter()
        self.errors: list[str] = []
        self.latencies: list[float] = []

    def record(self, status: str, instance: str, seconds: float) -> None:
        with self._lock:
            self.statuses[status] += 1
            self.instances[instance or "unknown"] += 1
            self.latencies.append(seconds)

    def record_error(self, message: str) -> None:
        with self._lock:
            self.statuses["error"] += 1
            if len(self.errors) < 10:
                self.errors.append(message)


def worker(url: str, deadline: float, tally: Tally) -> None:
    while time.monotonic() < deadline:
        request = urllib.request.Request(
            url, data=PAYLOAD, method="POST",
            headers={"content-type": "application/json"},
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                response.read()
                tally.record(
                    str(response.status),
                    response.headers.get("x-instance-id", ""),
                    time.perf_counter() - started,
                )
        except urllib.error.HTTPError as exc:
            tally.record(str(exc.code), exc.headers.get("x-instance-id", ""),
                         time.perf_counter() - started)
        except Exception as exc:  # connection refused, reset, timeout
            tally.record_error(f"{type(exc).__name__}: {exc}")


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(fraction * len(ordered)))
    return ordered[index] * 1000


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8080")
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args()

    url = f"{args.base.rstrip('/')}/v1/analyze"
    tally = Tally()
    deadline = time.monotonic() + args.seconds

    print(
        f"driving {url} for {args.seconds:g}s "
        f"with {args.concurrency} concurrent clients"
    )
    threads = [
        threading.Thread(target=worker, args=(url, deadline, tally), daemon=True)
        for _ in range(args.concurrency)
    ]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - started

    total = sum(tally.statuses.values())
    good = tally.statuses.get("200", 0)
    bad = total - good

    print(f"\nrequests      {total} in {elapsed:.1f}s ({total / elapsed:.0f}/s)")
    print(f"succeeded     {good}")
    print(f"failed        {bad}")
    print(f"latency       p50 {percentile(tally.latencies, 0.50):.1f}ms  "
          f"p99 {percentile(tally.latencies, 0.99):.1f}ms")
    print(f"by status     {dict(tally.statuses)}")
    print(f"by replica    {dict(tally.instances)}")
    for message in tally.errors:
        print(f"  error: {message}")

    if bad:
        print("\nFAILED: requests were dropped during the run")
        return 1
    if len(tally.instances) < 2:
        print("\nNote: only one replica answered; check the proxy is load balancing")
    print("\nPASSED: every request succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
