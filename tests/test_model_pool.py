"""WP2: the model/key pool rotates on rate limits and never silently stalls."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import settings
from app.services import model_pool as mp
from app.services import openai_client as oc


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch):
    monkeypatch.setattr(mp, "registry", mp.CircuitRegistry())


class _FakeCompletions:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls: list[str] = []

    def create(self, *, model, **_kw):
        self.calls.append(model)
        outcome = self.behaviour[model]
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=outcome))]
        )


def _fake_client(behaviour):
    completions = _FakeCompletions(behaviour)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def test_pool_rotates_to_next_model_on_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "ai_text_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "k1")
    monkeypatch.setattr(settings, "model_pool", "model-a,model-b")
    client, completions = _fake_client(
        {"model-a": RuntimeError("429 rate limit exceeded"), "model-b": "answer from b"}
    )
    monkeypatch.setattr(oc, "_get_client", lambda api_key=None: client)

    result = oc.chat(system="s", user="u")
    assert result == "answer from b"
    assert completions.calls == ["model-a", "model-b"]


def test_rate_limited_model_is_skipped_while_cooling_down(monkeypatch):
    monkeypatch.setattr(settings, "ai_text_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "k1")
    monkeypatch.setattr(settings, "model_pool", "model-a,model-b")
    client, completions = _fake_client(
        {"model-a": RuntimeError("429 rate limit exceeded"), "model-b": "b"}
    )
    monkeypatch.setattr(oc, "_get_client", lambda api_key=None: client)

    assert oc.chat(system="s", user="u") == "b"
    assert oc.chat(system="s", user="u") == "b"
    # model-a tried once, then skipped during cooldown.
    assert completions.calls == ["model-a", "model-b", "model-b"]


def test_pool_exhausted_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "ai_text_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "k1")
    monkeypatch.setattr(settings, "model_pool", "model-a")
    client, _ = _fake_client({"model-a": RuntimeError("429 rate limit exceeded")})
    monkeypatch.setattr(oc, "_get_client", lambda api_key=None: client)

    assert oc.chat(system="s", user="u") is None


def test_codex_failure_falls_through_to_pool(monkeypatch):
    monkeypatch.setattr(settings, "ai_text_provider", "codex")
    monkeypatch.setattr(settings, "openai_api_key", "k1")
    monkeypatch.setattr(settings, "model_pool", "model-a")
    monkeypatch.setattr(oc, "_chat_with_codex", lambda **_kw: None)
    client, completions = _fake_client({"model-a": "pool answer"})
    monkeypatch.setattr(oc, "_get_client", lambda api_key=None: client)

    assert oc.chat(system="s", user="u") == "pool answer"
    assert completions.calls == ["model-a"]


def test_key_pool_rotates_on_per_key_limit(monkeypatch):
    monkeypatch.setattr(settings, "ai_text_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "k1")
    monkeypatch.setattr(settings, "openai_api_keys", "k1,k2")
    monkeypatch.setattr(settings, "model_pool", "model-a")

    calls: list[str] = []

    def _client_for(api_key=None):
        def create(*, model, **_kw):
            calls.append(f"{api_key}:{model}")
            if api_key == "k1":
                raise RuntimeError("429 rate limit exceeded")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="via k2"))]
            )

        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )

    monkeypatch.setattr(oc, "_get_client", _client_for)
    assert oc.chat(system="s", user="u") == "via k2"
    assert calls == ["k1:model-a", "k2:model-a"]
