#!/usr/bin/env python3
"""Black-box checks against a running instance.

Standard library only, and run inside a container, so the host needs nothing
but Docker. Exits non-zero on the first failed check.

    python smoke.py http://app:8000
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

TIMEOUT = 5.0


class SmokeFailure(AssertionError):
    pass


def call(
    base: str, path: str, method: str = "GET", body: dict[str, Any] | None = None
) -> tuple[int, Any, dict[str, str]]:
    """Return (status, parsed_body, headers). HTTP errors are results, not raises."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{base}{path}",
        data=data,
        method=method,
        headers={"content-type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            headers = {k.lower(): v for k, v in response.headers.items()}
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        headers = {k.lower(): v for k, v in exc.headers.items()}
        status = exc.code

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = raw.decode("utf-8", "replace")
    return status, parsed, headers


def check(name: str, condition: bool, detail: str = "") -> None:
    if not condition:
        raise SmokeFailure(f"{name}: FAILED {detail}".rstrip())
    print(f"  ok  {name}")


def main(base: str) -> int:
    base = base.rstrip("/")
    print(f"smoke test against {base}")

    status, body, headers = call(base, "/healthz")
    check("GET /healthz returns 200", status == 200, f"got {status}")
    check("health body reports ok", body.get("status") == "ok", str(body))
    check("response carries x-request-id", bool(headers.get("x-request-id")))

    status, body, _ = call(base, "/readyz")
    check("GET /readyz returns 200", status == 200, f"got {status}")

    # A known input with a hand-checked expected answer, so this catches a
    # logic regression and not merely "the port is open".
    status, body, _ = call(
        base, "/v1/analyze", "POST", {"text": "the cat the hat", "top_n": 2}
    )
    check("POST /v1/analyze returns 200", status == 200, f"got {status} {body}")
    check("word count is correct", body.get("words") == 4, str(body))
    check("unique word count is correct", body.get("unique_words") == 3, str(body))
    check(
        "top word is the repeated one",
        body.get("top_words", [{}])[0] == {"word": "the", "count": 2},
        str(body.get("top_words")),
    )
    check("sha256 is 64 hex chars", len(str(body.get("sha256"))) == 64, str(body))

    status, body, _ = call(base, "/v1/analyze", "POST", {"text": ""})
    check("empty text is rejected with 400", status == 400, f"got {status}")
    check("error body is machine-readable", body.get("error") == "invalid_request")

    status, body, _ = call(base, "/v1/analyze", "POST", {"text": "ok", "nope": 1})
    check("unknown field is rejected with 400", status == 400, f"got {status}")

    status, body, _ = call(base, "/metrics")
    check("GET /metrics returns 200", status == 200, f"got {status}")
    check("metrics include the request counter", "http_requests_total" in str(body))

    print("\nall smoke checks passed")
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    try:
        sys.exit(main(target))
    except SmokeFailure as failure:
        print(f"\n{failure}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as failure:
        print(f"\ncould not reach {target}: {failure}", file=sys.stderr)
        sys.exit(2)
