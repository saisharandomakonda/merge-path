"""A patch branch must carry the patch and nothing of ours.

On 2026-08-01 every validated fix for a Python project died one step before
its pull request: `git add -A` had swept our per-repo virtualenv into the
commit, and GitHub rejected the push for oversized files. These tests run real
git in a temp repo — the failure was in the interaction with git, so a mocked
git would not have caught it.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from app.services.git_ops import _commit_local, _exclude_our_scaffolding

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _run(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False
    )


@pytest.fixture()
def repo(tmp_path):
    """A clone-like repo with an `origin/main` base, as ensure_clone leaves it."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _run(origin, "init", "-q", "-b", "main")
    _run(origin, "config", "user.email", "t@t")
    _run(origin, "config", "user.name", "t")
    (origin / "app.py").write_text("value = 1\n")
    _run(origin, "add", "-A")
    _run(origin, "commit", "-q", "-m", "base")

    work = tmp_path / "work"
    _run(tmp_path, "clone", "-q", str(origin), str(work))
    _run(work, "config", "user.email", "t@t")
    _run(work, "config", "user.name", "t")
    return work


def _tracked(repo) -> set[str]:
    out = _run(repo, "ls-tree", "-r", "--name-only", "HEAD").stdout
    return {line for line in out.splitlines() if line}


def test_our_virtualenv_never_enters_the_commit(repo):
    _exclude_our_scaffolding(repo)
    venv = repo / ".mergepath-venv" / "lib"
    venv.mkdir(parents=True)
    (venv / "huge.so").write_text("x" * 1000)
    (repo / ".mergepath-install-ok").write_text("python\n")
    (repo / "app.py").write_text("value = 2\n")  # the actual fix

    sha = _commit_local(repo, "mergepath/issue-1", "fix: thing", run_id=1)
    assert sha
    files = _tracked(repo)
    assert "app.py" in files
    assert not any(name.startswith(".mergepath") for name in files), files


def test_previous_issues_work_is_cleared_before_a_new_patch(repo):
    """A clone is reused across issues; the previous run's edits must not ride
    along into the next pull request."""
    from app.services.git_ops import reset_to_base

    (repo / "leftover.txt").write_text("from a previous issue\n")
    _run(repo, "checkout", "-q", "-B", "mergepath/issue-old")
    _run(repo, "add", "-A")
    _run(repo, "commit", "-q", "-m", "previous issue")

    assert reset_to_base(repo) is not None
    assert not (repo / "leftover.txt").exists()

    (repo / "app.py").write_text("value = 3\n")  # this run's fix
    sha = _commit_local(repo, "mergepath/issue-2", "fix: second thing", run_id=1)
    assert sha

    files = _tracked(repo)
    assert "app.py" in files
    assert "leftover.txt" not in files, "previous issue's commit leaked into this branch"
    # Exactly one commit on top of the pristine base.
    count = _run(repo, "rev-list", "--count", "origin/main..HEAD").stdout.strip()
    assert count == "1", f"expected a single commit, got {count}"


def test_reset_keeps_the_expensive_virtualenv(repo):
    """Rebuilding a per-repo venv every run would cost more than it saves."""
    from app.services.git_ops import reset_to_base

    _exclude_our_scaffolding(repo)
    venv = repo / ".mergepath-venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    reset_to_base(repo)
    assert (venv / "python").exists()


def test_codex_scratch_files_never_reach_a_pull_request(repo):
    """`fix_plan.json` is our planning artefact; it reached a real PR once."""
    _exclude_our_scaffolding(repo)
    (repo / "fix_plan.json").write_text('{"root_cause": "internal"}')
    (repo / "response.txt").write_text("model output")
    (repo / "app.py").write_text("value = 9\n")

    assert _commit_local(repo, "mergepath/issue-4", "fix: thing", run_id=1)
    files = _tracked(repo)
    assert "app.py" in files
    assert "fix_plan.json" not in files
    assert "response.txt" not in files


def test_no_changes_means_no_commit(repo):
    _exclude_our_scaffolding(repo)
    (repo / ".mergepath-install-ok").write_text("python\n")  # ours only
    assert _commit_local(repo, "mergepath/issue-3", "fix: nothing", run_id=1) is None
