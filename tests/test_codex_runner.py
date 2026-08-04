from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace

from app.services import codex_runner
from app.services.codex_runner import CodexInvocation, CodexRunner


def _init_repo(cwd):
    cwd.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.email", "test@mergepath.local"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "Mergepath Test"], cwd=cwd, check=True)
    (cwd / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=cwd, check=True)


def test_health_check_requires_codex_binary(tmp_env, monkeypatch):
    monkeypatch.setattr(codex_runner.shutil, "which", lambda _binary: None)

    assert CodexRunner(binary="missing-codex").health_check() is False


def test_health_check_runs_codex_version(tmp_env, monkeypatch):
    monkeypatch.setattr(codex_runner.shutil, "which", lambda _binary: "codex")
    monkeypatch.setattr(
        codex_runner.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="codex 1.0", stderr=""),
    )

    assert CodexRunner(binary="codex").health_check() is True


def test_invoke_runs_codex_subprocess_and_captures_diff(tmp_env, tmp_path, monkeypatch):
    cwd = tmp_path / "repo"
    _init_repo(cwd)
    real_run = codex_runner.subprocess.run
    seen: dict[str, object] = {}

    def run(args, **kwargs):
        if args and args[0] == "codex":
            seen["args"] = args
            seen["input"] = kwargs.get("input")
            seen["env"] = kwargs.get("env")
            (cwd / "README.md").write_text("# demo\n\nchanged by codex\n", encoding="utf-8")
            (cwd / "fix_plan.json").write_text(
                '{"root_cause":"missing guard","target_files":["README.md"]}',
                encoding="utf-8",
            )
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")
        return real_run(args, **kwargs)

    monkeypatch.setattr(codex_runner.shutil, "which", lambda _binary: "codex")
    monkeypatch.setattr(codex_runner.subprocess, "run", run)

    res = CodexRunner(binary="codex").invoke(
        CodexInvocation(
            cwd=str(cwd),
            prompt="plan",
            files_in_scope=["README.md"],
            max_loc=80,
            output_target="fix_plan.json",
        )
    )

    assert res.success
    assert res.diff is not None
    assert res.files_modified == ["README.md"]
    assert res.files_added == ["fix_plan.json"]
    assert res.output_text and "missing guard" in res.output_text
    args = seen["args"]
    assert args[1:5] == ["-a", "never", "-s", "workspace-write"]
    assert "--cd" in args
    assert "--prompt-file" not in args
    assert "--non-interactive" not in args
    assert "--scope" not in args
    assert "Write the requested structured output to `fix_plan.json`." in seen["input"]


def test_invoke_can_capture_last_message(tmp_env, tmp_path, monkeypatch):
    cwd = tmp_path / "repo"
    _init_repo(cwd)
    real_run = codex_runner.subprocess.run
    seen: dict[str, object] = {}

    def run(args, **kwargs):
        if args and args[0] == "codex":
            seen["args"] = args
            seen["input"] = kwargs.get("input")
            (cwd / "response.txt").write_text("final answer", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")
        return real_run(args, **kwargs)

    monkeypatch.setattr(codex_runner.shutil, "which", lambda _binary: "codex")
    monkeypatch.setattr(codex_runner.subprocess, "run", run)

    res = CodexRunner(binary="codex").invoke(
        CodexInvocation(
            cwd=str(cwd),
            prompt="answer",
            output_target="response.txt",
            capture_last_message=True,
        )
    )

    assert res.success
    assert res.output_text == "final answer"
    args = seen["args"]
    assert "--output-last-message" in args
    assert "response.txt" in args
    assert "Return the requested output as your final response." in seen["input"]
    assert "Do not edit files." in seen["input"]


def test_a_subscription_login_is_never_overridden_by_an_api_key(tmp_path, monkeypatch):
    """A stored `codex login` means a paid plan. Injecting an API key would
    silently route every run to metered API billing instead."""
    from app.config import settings as app_settings
    from app.services import codex_runner

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(app_settings, "codex_api_key", "sk-should-not-be-used")

    assert codex_runner.has_stored_login() is False

    (tmp_path / "auth.json").write_text('{"tokens": {"access_token": "x"}}')
    assert codex_runner.has_stored_login() is True


def test_env_prefers_stored_login_then_falls_back_to_the_key(tmp_path, monkeypatch):
    from app.config import settings as app_settings
    from app.services import codex_runner

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient")
    monkeypatch.setattr(app_settings, "codex_api_key", "sk-configured")

    captured = {}

    def _fake_run(cmd, **kwargs):
        captured.update(kwargs.get("env") or {})
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.setattr(shutil, "which", lambda _b: "/usr/bin/codex")

    runner = codex_runner.CodexRunner()
    inv = codex_runner.CodexInvocation(cwd=str(tmp_path), prompt="p")

    # No stored login: the configured key authenticates the CLI.
    runner.invoke(inv)
    assert captured.get("OPENAI_API_KEY") == "sk-configured"

    # Stored login present: no API key reaches the subprocess at all.
    captured.clear()
    (tmp_path / "auth.json").write_text('{"tokens": {"access_token": "x"}}')
    runner.invoke(inv)
    assert "OPENAI_API_KEY" not in captured
    assert "CODEX_API_KEY" not in captured
