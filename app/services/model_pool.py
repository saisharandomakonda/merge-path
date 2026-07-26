"""WP2: model/key failover pool with per-entry circuit breakers.

The owner directive is that "no progress" is a failure state: a single model
hitting its rate limit must never stall the pipeline.  The pool holds an
ordered list of candidate models and API keys; each (model, key) pair carries
its own breaker.  A rate-limited pair cools down briefly; a repeatedly failing
pair opens for longer.  Callers iterate available pairs in order and report
outcomes back.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.config import settings

RATE_LIMIT_COOLDOWN_SECONDS = 60.0
FAILURE_THRESHOLD = 3
FAILURE_COOLDOWN_SECONDS = 900.0

PoolKey = tuple[str, str, int]  # (provider, model, key_index)


@dataclass
class _Breaker:
    failures: int = 0
    open_until: float = 0.0


@dataclass
class CircuitRegistry:
    """In-process breaker state per (provider, model, key_index)."""

    _entries: dict[PoolKey, _Breaker] = field(default_factory=dict)

    def _entry(self, key: PoolKey) -> _Breaker:
        return self._entries.setdefault(key, _Breaker())

    def available(self, key: PoolKey) -> bool:
        return time.monotonic() >= self._entry(key).open_until

    def record_rate_limit(self, key: PoolKey, cooldown: float = RATE_LIMIT_COOLDOWN_SECONDS) -> None:
        entry = self._entry(key)
        entry.open_until = time.monotonic() + cooldown

    def record_failure(self, key: PoolKey) -> None:
        entry = self._entry(key)
        entry.failures += 1
        if entry.failures >= FAILURE_THRESHOLD:
            entry.open_until = time.monotonic() + FAILURE_COOLDOWN_SECONDS
            entry.failures = 0

    def record_success(self, key: PoolKey) -> None:
        self._entries[key] = _Breaker()


registry = CircuitRegistry()


def pool_models() -> list[str]:
    """Ordered candidate models: MODEL_POOL (comma-separated) or the default."""
    raw = (getattr(settings, "model_pool", "") or "").strip()
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    return [settings.openai_model]


def pool_api_keys() -> list[str]:
    """Ordered candidate API keys: OPENAI_API_KEYS (comma-separated) or the single key."""
    raw = (getattr(settings, "openai_api_keys", None) or "").strip()
    if raw:
        return [k.strip() for k in raw.split(",") if k.strip()]
    return [settings.openai_api_key] if settings.openai_api_key else []


def is_rate_limit_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "429" in text or "rate limit" in text or "rate_limit" in text or "quota" in text
