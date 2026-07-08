from __future__ import annotations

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
