"""A patch is judged on what it changed, not the repo's pre-existing state."""

from __future__ import annotations

from app.services.differential_validation import (
    _failure_count,
    run_differential_tests,
    scope_lint_command,
)


def test_lint_is_scoped_to_patch_files():
    assert scope_lint_command("ruff check .", ["a/b.py", "c.py"]) == "ruff check a/b.py c.py"
    assert scope_lint_command("eslint ./", ["x.js"]) == "eslint x.js"


def test_lint_scope_falls_back_when_no_source_files():
    assert scope_lint_command("ruff check .", ["fix_plan.json"]) == "ruff check ."
    assert scope_lint_command("ruff check .", []) == "ruff check ."


def test_failure_count_parsing():
    assert _failure_count("=== 3 failed, 10 passed ===") == 3
    assert _failure_count("all good") is None


def _fake_runner(monkeypatch, outputs):
    """Feed scripted results to the sandbox runner in call order."""
    from types import SimpleNamespace

    calls = {"n": 0}

    def _run(command, *, cwd, timeout=600, env=None):
        idx = min(calls["n"], len(outputs) - 1)
        calls["n"] += 1
        code, text = outputs[idx]
        return SimpleNamespace(exit_code=code, stdout=text, stderr="", timed_out=False)

    monkeypatch.setattr("app.services.differential_validation.runner.run", _run)
    monkeypatch.setattr(
        "app.services.differential_validation._git", lambda *a, **k: (0, "", "")
    )
    return calls


def test_pre_existing_failures_do_not_condemn_the_patch(monkeypatch, tmp_path):
    """Suite already red with the same failures -> not our regression."""
    _fake_runner(monkeypatch, [(1, "=== 4 failed, 2 passed ==="), (1, "=== 4 failed, 2 passed ===")])
    result = run_differential_tests(tmp_path, "pytest -x", env={})
    assert result["passed"] is True
    assert result["reason"] == "pre_existing_failures"
    assert result["baseline_compared"] is True


def test_new_failures_are_a_regression(monkeypatch, tmp_path):
    _fake_runner(monkeypatch, [(1, "=== 6 failed, 0 passed ==="), (1, "=== 4 failed, 2 passed ===")])
    result = run_differential_tests(tmp_path, "pytest -x", env={})
    assert result["passed"] is False
    assert result["reason"] == "regression"


def test_breaking_a_green_suite_is_a_regression(monkeypatch, tmp_path):
    _fake_runner(monkeypatch, [(1, "=== 1 failed ==="), (0, "=== 12 passed ===")])
    result = run_differential_tests(tmp_path, "pytest -x", env={})
    assert result["passed"] is False
    assert result["reason"] == "regression"


def test_green_run_needs_no_baseline(monkeypatch, tmp_path):
    _fake_runner(monkeypatch, [(0, "=== 12 passed ===")])
    result = run_differential_tests(tmp_path, "pytest -x", env={})
    assert result["passed"] is True
    assert result["baseline_compared"] is False
