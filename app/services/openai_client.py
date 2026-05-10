"""Direct OpenAI Chat API wrapper.

Used for the text-generation tasks where invoking the Codex CLI subprocess is
overkill: no-brainer LLM judgment, issue-comment drafting, PR title/body
drafting. Code-edit tasks (plan + patch) keep going through ``CodexRunner``.

The wrapper is deliberately small: one method, ``chat(...)``, returns the raw
assistant text or ``None`` on failure. Callers do their own validation and
fall back to deterministic templates / heuristics when ``None`` is returned.

Honors ``CODEX_FAKE_MODE``: in fake mode we never reach the network, we just
return a deterministic stub keyed by the ``stub`` argument.
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.utils.logging import get_logger

_log = get_logger(__name__)

try:
    from openai import OpenAI  # type: ignore
except Exception:  # pragma: no cover
    OpenAI = None  # type: ignore


_client: Any | None = None


def _get_client() -> Any | None:
    global _client
    if _client is not None:
        return _client
    if OpenAI is None:
        return None
    if not settings.openai_api_key:
        return None
    try:
        _client = OpenAI(api_key=settings.openai_api_key)
    except Exception as exc:  # pragma: no cover
        _log.warning("openai client init failed: %s", exc)
        return None
    return _client


def chat(
    *,
    system: str,
    user: str,
    model: str | None = None,
    max_tokens: int = 800,
    temperature: float = 0.2,
    stub: str | None = None,
) -> str | None:
    """Single-turn chat completion.

    Returns ``None`` if the call failed for any reason — callers should fall
    back to a deterministic path.

    In ``CODEX_FAKE_MODE`` we never touch the network and return ``stub`` (or a
    generic placeholder).
    """
    if settings.codex_fake_mode:
        return stub if stub is not None else "[fake openai_client] stub response"

    client = _get_client()
    if client is None:
        _log.warning("openai client unavailable (no key or sdk import failed)")
        return None
    use_model = model or settings.openai_model
    try:
        resp = client.chat.completions.create(
            model=use_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            temperature=temperature,
        )
    except Exception as exc:
        _log.warning("openai chat failed model=%s err=%s", use_model, exc)
        return None
    try:
        return (resp.choices[0].message.content or "").strip()
    except Exception:  # pragma: no cover
        return None


def health_check() -> dict[str, Any]:
    """Lightweight reporting helper used by /settings."""
    return {
        "openai_key_set": bool(settings.openai_api_key),
        "codex_key_set": bool(settings.codex_api_key),
        "openai_model": settings.openai_model,
        "fake_mode": bool(settings.codex_fake_mode),
    }
