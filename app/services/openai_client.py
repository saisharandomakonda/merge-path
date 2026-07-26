"""Switchable text-generation wrapper.

Used for no-brainer LLM judgment, issue-comment drafting, PR title/body
drafting, and discussion replies. ``AI_TEXT_PROVIDER=codex`` uses the
authenticated Codex CLI; ``AI_TEXT_PROVIDER=openai`` uses the OpenAI API.

The wrapper is deliberately small: one method, ``chat(...)``, returns the raw
assistant text or ``None`` on failure. Callers do their own validation and
fall back to deterministic templates / heuristics when ``None`` is returned.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.config import settings
from app.services.codex_runner import CodexInvocation, CodexRunner
from app.utils.logging import get_logger

_log = get_logger(__name__)

try:
    from openai import OpenAI  # type: ignore
except Exception:  # pragma: no cover
    OpenAI = None  # type: ignore


_client: Any | None = None


_clients_by_key: dict[str, Any] = {}


def _get_client(api_key: str | None = None) -> Any | None:
    global _client
    key = api_key or settings.openai_api_key
    if key is None:
        return None
    cached = _clients_by_key.get(key)
    if cached is not None:
        return cached
    if _client is not None and api_key is None:
        return _client
    if OpenAI is None:
        return None
    try:
        built = OpenAI(api_key=key)
    except Exception as exc:  # pragma: no cover
        _log.warning("openai client init failed: %s", exc)
        return None
    _clients_by_key[key] = built
    if api_key is None:
        _client = built
    return built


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
    """
    provider = (settings.ai_text_provider or "openai").strip().lower()
    if provider == "codex":
        result = _chat_with_codex(
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
            stub=stub,
        )
        if result is not None:
            return result
        # WP2: Codex unavailable/limited must not stall progress — fall
        # through to the API model pool.
        _log.warning("codex text path unavailable; falling back to model pool")

    return _chat_via_pool(
        system=system, user=user, model=model, max_tokens=max_tokens, temperature=temperature
    )


def _chat_via_pool(
    *,
    system: str,
    user: str,
    model: str | None,
    max_tokens: int,
    temperature: float,
) -> str | None:
    """Try each available (model, key) pair in order; rotate on limit/failure."""
    from app.services import model_pool as mp

    keys = mp.pool_api_keys()
    if not keys:
        _log.warning("openai client unavailable (no key configured)")
        return None
    models = [model] if model else mp.pool_models()
    for use_model in models:
        for key_index, api_key in enumerate(keys):
            pool_key = ("openai", use_model, key_index)
            if not mp.registry.available(pool_key):
                continue
            client = _get_client(api_key)
            if client is None:
                return None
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
                if mp.is_rate_limit_error(exc):
                    mp.registry.record_rate_limit(pool_key)
                    _log.warning("model rate-limited, rotating model=%s key=%d", use_model, key_index)
                else:
                    mp.registry.record_failure(pool_key)
                    _log.warning("openai chat failed model=%s err=%s", use_model, exc)
                continue
            mp.registry.record_success(pool_key)
            try:
                return (resp.choices[0].message.content or "").strip()
            except Exception:  # pragma: no cover
                return None
    _log.error("model_pool_exhausted: every configured model/key is limited or failing")
    return None


def _chat_with_codex(
    *,
    system: str,
    user: str,
    max_tokens: int,
    temperature: float,
    stub: str | None,
) -> str | None:
    """Generate a single text response through the authenticated Codex CLI."""
    _ = (max_tokens, temperature, stub)
    with tempfile.TemporaryDirectory(prefix="mergepath-codex-text-") as tmp:
        cwd = Path(tmp)
        try:
            subprocess.run(["git", "init", "-q"], cwd=cwd, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "mergepath@local"],
                cwd=cwd,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Mergepath"],
                cwd=cwd,
                check=True,
                capture_output=True,
            )
            (cwd / "README.md").write_text("# text generation task\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=cwd, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=cwd, check=True, capture_output=True)
        except Exception as exc:
            _log.warning("codex text temp repo init failed: %s", exc)
            return None

        prompt = (
            "You are completing a single text-generation task for Mergepath.\n"
            "Follow the system instructions exactly and return only the final answer.\n\n"
            "## System instructions\n"
            f"{system}\n\n"
            "## User prompt\n"
            f"{user}\n\n"
            "Do not include a preamble, explanation, code fence, or sign-off."
        )
        runner = CodexRunner()
        last_error: str | None = None
        for attempt in range(3):
            res = runner.invoke(
                CodexInvocation(
                    cwd=str(cwd),
                    prompt=prompt,
                    files_in_scope=[],
                    max_loc=0,
                    timeout_seconds=settings.codex_text_timeout,
                    output_target="response.txt",
                    capture_last_message=True,
                )
            )
            if not res.success:
                last_error = res.error or f"codex_exit_{res.exit_code}"
                _log.warning("codex text generation failed attempt=%s: %s", attempt + 1, last_error)
                continue
            if res.output_text:
                return res.output_text.strip()
            last_error = "missing_response_txt"
            _log.warning("codex text generation produced no response.txt attempt=%s", attempt + 1)
        _log.warning("codex text generation exhausted retries: %s", last_error)
        return None


def health_check() -> dict[str, Any]:
    """Lightweight reporting helper used by /settings."""
    return {
        "ai_text_provider": settings.ai_text_provider,
        "openai_key_set": bool(settings.openai_api_key),
        "codex_key_set": bool(settings.codex_api_key),
        "openai_model": settings.openai_model,
    }
