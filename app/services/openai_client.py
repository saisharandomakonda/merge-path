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
    """
    provider = (settings.ai_text_provider or "openai").strip().lower()
    if provider == "codex":
        return _chat_with_codex(
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
            stub=stub,
        )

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
            "Follow the system instructions exactly and write only the final answer "
            "to `response.txt`.\n\n"
            "## System instructions\n"
            f"{system}\n\n"
            "## User prompt\n"
            f"{user}\n\n"
            "Do not include a preamble, explanation, code fence, or sign-off in `response.txt`."
        )
        runner = CodexRunner()
        last_error: str | None = None
        for attempt in range(3):
            res = runner.invoke(
                CodexInvocation(
                    cwd=str(cwd),
                    prompt=prompt,
                    files_in_scope=["response.txt"],
                    max_loc=0,
                    timeout_seconds=settings.codex_text_timeout,
                    output_target="response.txt",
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
