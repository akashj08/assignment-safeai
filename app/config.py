"""Runtime configuration, read from the environment exactly once at import.

Every value has a default that works on a laptop with no setup, so the
service starts with zero required environment variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    """Immutable view of the service configuration."""

    version: str
    instance_id: str
    max_text_chars: int
    max_top_n: int

    @classmethod
    def from_env(cls) -> "Settings":
        from app import __version__

        return cls(
            version=os.getenv("APP_VERSION") or __version__,
            # Defaults to the container ID, which makes it obvious which
            # replica answered a request during a rolling update.
            instance_id=os.getenv("INSTANCE_ID") or os.uname().nodename,
            max_text_chars=_int_env("MAX_TEXT_CHARS", 10_000, 1, 1_000_000),
            max_top_n=_int_env("MAX_TOP_N", 20, 1, 100),
        )


settings = Settings.from_env()
