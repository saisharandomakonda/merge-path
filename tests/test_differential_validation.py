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


def test_missing_baseline_does_not_condemn_the_patch(monkeypatch, tmp_path):
    """A stash we could not take says nothing about the change (155 patches/day)."""
    _fake_runner(monkeypatch, [(1, "=== 4 failed ===")])
    monkeypatch.setattr(
        "app.services.differential_validation._git", lambda *a, **k: (1, "", "no commits")
    )
    result = run_differential_tests(tmp_path, "pytest -x", env={})
    assert result["passed"] is True
    assert result["reason"] == "baseline_unavailable"
    assert result["baseline_compared"] is False


# --- lint is differential too, not merely scoped ---------------------------

_DIRTY = "app/thing.py:10:5: E501 line too long\napp/thing.py:22:1: F401 unused import\n"


def test_pre_existing_lint_findings_do_not_block_a_patch(monkeypatch, tmp_path):
    """The same violations before and after: the file's debt, not our patch."""
    from app.services.differential_validation import run_scoped_lint

    # Line numbers shift with the patch; the finding is still the same one.
    after = "app/thing.py:14:5: E501 line too long\napp/thing.py:26:1: F401 unused import\n"
    _fake_runner(monkeypatch, [(1, after), (1, _DIRTY)])
    result = run_scoped_lint(tmp_path, "ruff check .", ["app/thing.py"], env={})
    assert result["passed"] is True
    assert result["reason"] == "pre_existing_lint_findings"
    assert result["introduced_count"] == 0


def test_a_lint_finding_the_patch_introduces_still_fails(monkeypatch, tmp_path):
    from app.services.differential_validation import run_scoped_lint

    after = _DIRTY + "app/thing.py:31:9: E711 comparison to None\n"
    _fake_runner(monkeypatch, [(1, after), (1, _DIRTY)])
    result = run_scoped_lint(tmp_path, "ruff check .", ["app/thing.py"], env={})
    assert result["passed"] is False
    assert result["reason"] == "introduced_lint_findings"
    assert any("E711" in item for item in result["introduced"])


def test_clean_lint_skips_the_baseline_run(monkeypatch, tmp_path):
    from app.services.differential_validation import run_scoped_lint

    calls = _fake_runner(monkeypatch, [(0, "All checks passed!")])
    result = run_scoped_lint(tmp_path, "ruff check .", ["app/thing.py"], env={})
    assert result["passed"] is True
    assert result["baseline_compared"] is False
    assert calls["n"] == 1


def test_lint_without_a_baseline_does_not_condemn_the_patch(monkeypatch, tmp_path):
    from app.services.differential_validation import run_scoped_lint

    _fake_runner(monkeypatch, [(1, _DIRTY)])
    monkeypatch.setattr(
        "app.services.differential_validation._git", lambda *a, **k: (1, "", "cannot stash")
    )
    result = run_scoped_lint(tmp_path, "ruff check .", ["app/thing.py"], env={})
    assert result["passed"] is True
    assert result["reason"] == "lint_baseline_unavailable"


def test_evidence_summary_names_baseline_and_regression(db):
    """The validation reviewer reads these keys by name; they must be present."""
    from app.db.models import Issue, Patch, Repository, User, ValidationResult
    from app.services.contribution_proposer import _validation_summary

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/u/vs",
        upstream_owner="u",
        upstream_name="vs",
        fork_url="https://github.com/o/vs",
        fork_owner="o",
        fork_name="vs",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id, github_number=5, title="t", github_state="open",
        github_url="https://github.com/u/vs/issues/5",
    )
    db.add(issue)
    db.flush()
    patch = Patch(issue_id=issue.id, files_modified=["a.py"], loc_added=1, loc_removed=0)
    db.add(patch)
    db.flush()
    db.add(ValidationResult(patch_id=patch.id, command="lint", exit_code=0, passed=True))
    db.add(ValidationResult(patch_id=patch.id, command="test", exit_code=1, passed=True))
    db.flush()

    summary = _validation_summary(db, patch)
    assert summary["baseline"] == "passed"
    assert summary["regression"] == "passed"


def test_validation_reviewer_allows_a_complete_summary():
    from types import SimpleNamespace

    from app.services.independent_review import _validation

    ctx = SimpleNamespace(
        proposal=SimpleNamespace(action_type="open_pr"),
        evidence=SimpleNamespace(validation_summary={"baseline": "passed", "regression": "passed"}),
    )
    assert _validation(ctx).verdict == "allow"


def test_proposal_binds_to_the_approved_policy_when_one_exists(db):
    """Operator approval must actually govern proposals, not sit unused."""
    from app.services.action_ledger import create_policy_version
    from app.services.contribution_proposer import _ensure_shadow_action_policy

    shadow = _ensure_shadow_action_policy(db)
    assert shadow.status == "shadow"  # fail-closed default on a fresh install

    approved = create_policy_version(
        db, policy_type="action", version="operator-1",
        parameters={"allowed_actions": ["open_pr"]},
        created_by="human", status="active", approved_by="owner",
    )
    db.flush()
    assert _ensure_shadow_action_policy(db).id == approved.id


def test_pr_body_never_claims_validation_it_could_not_prove(db):
    """A run that passed only for want of a baseline proves nothing."""
    from app.db.models import Issue, Patch, Repository, User, ValidationResult
    from app.services.pr_writer import validation_line

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id, upstream_url="https://github.com/u/vl", upstream_owner="u",
        upstream_name="vl", fork_url="https://github.com/o/vl", fork_owner="o", fork_name="vl",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id, github_number=7, title="t", github_state="open",
        github_url="https://github.com/u/vl/issues/7",
    )
    db.add(issue)
    db.flush()
    patch = Patch(issue_id=issue.id, files_modified=["a.py"])
    db.add(patch)
    db.flush()
    db.add(ValidationResult(
        patch_id=patch.id, command="test", command_text="pytest -x (not run)",
        exit_code=0, passed=True, stderr="tests_not_runnable_locally:venv_failed",
    ))
    db.add(ValidationResult(
        patch_id=patch.id, command="lint", command_text="ruff check a.py",
        exit_code=1, passed=True, stderr="lint_baseline_unavailable",
    ))
    db.flush()
    assert validation_line(db, patch) == ""


def test_pr_body_states_the_checks_that_did_run(db):
    from app.db.models import Issue, Patch, Repository, User, ValidationResult
    from app.services.pr_writer import validation_line

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id, upstream_url="https://github.com/u/vl2", upstream_owner="u",
        upstream_name="vl2", fork_url="https://github.com/o/vl2", fork_owner="o", fork_name="vl2",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id, github_number=8, title="t", github_state="open",
        github_url="https://github.com/u/vl2/issues/8",
    )
    db.add(issue)
    db.flush()
    patch = Patch(issue_id=issue.id, files_modified=["a.py"])
    db.add(patch)
    db.flush()
    db.add(ValidationResult(
        patch_id=patch.id, command="lint", command_text="ruff check a.py",
        exit_code=1, passed=True, stderr="pre_existing_lint_findings",
    ))
    db.flush()
    line = validation_line(db, patch)
    assert "ruff check a.py" in line
    assert "no new findings" in line
