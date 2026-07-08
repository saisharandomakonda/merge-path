from __future__ import annotations

from app.services import openai_client
from app.services.codex_runner import CodexResult


def test_chat_uses_codex_provider(tmp_env, monkeypatch):
    from app.config import settings as cfg

    seen = {}

    def invoke(self, inv):
        seen["prompt"] = inv.prompt
        seen["files_in_scope"] = inv.files_in_scope
        seen["output_target"] = inv.output_target
        seen["capture_last_message"] = inv.capture_last_message
        return CodexResult(success=True, output_text="short grounded comment")

    monkeypatch.setattr(cfg, "ai_text_provider", "codex")
    monkeypatch.setattr("app.services.openai_client.CodexRunner.invoke", invoke)

    out = openai_client.chat(system="system rules", user="issue context")

    assert out == "short grounded comment"
    assert seen["files_in_scope"] == []
    assert seen["output_target"] == "response.txt"
    assert seen["capture_last_message"] is True
    assert "system rules" in seen["prompt"]
    assert "issue context" in seen["prompt"]


def test_chat_returns_none_when_codex_generation_fails(tmp_env, monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "ai_text_provider", "codex")
    monkeypatch.setattr(
        "app.services.openai_client.CodexRunner.invoke",
        lambda self, inv: CodexResult(success=False, error="codex_exit_1"),
    )

    assert openai_client.chat(system="system", user="user") is None


def test_chat_retries_when_codex_omits_response_file(tmp_env, monkeypatch):
    from app.config import settings as cfg

    calls = {"n": 0}

    def invoke(self, inv):
        calls["n"] += 1
        if calls["n"] == 1:
            return CodexResult(success=True, output_text=None)
        return CodexResult(success=True, output_text="retry worked")

    monkeypatch.setattr(cfg, "ai_text_provider", "codex")
    monkeypatch.setattr("app.services.openai_client.CodexRunner.invoke", invoke)

    assert openai_client.chat(system="system", user="user") == "retry worked"
    assert calls["n"] == 2
