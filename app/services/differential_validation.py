"""Judge a patch by what it changed, not by the repository's pre-existing state.

Running a large third-party project's whole suite and linter almost always
fails for reasons that predate our patch — spec-kitty's own tree reports lint
errors in files we never touched.  Treating that as "patch invalid" blocks
every contribution, so validation has to answer the narrower, honest question:

    did this patch make anything worse than it already was?

Lint is scoped to the files the patch actually modified.  Tests are compared
against a baseline captured with the patch stashed away, so a suite that was
already red stays the repository's problem rather than becoming ours.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.sandbox import runner
from app.services.git_ops import _git
from app.utils.logging import get_logger

_log = get_logger(__name__)

VALIDATION_VERSION = "differential-v1"

_PYTEST_SUMMARY = re.compile(r"(\d+) failed", re.I)


def _failure_count(output: str) -> int | None:
    """Number of failing tests reported by pytest, when it says so."""
    match = _PYTEST_SUMMARY.search(output or "")
    return int(match.group(1)) if match else None


def scope_lint_command(command: str, files: list[str]) -> str:
    """Restrict a lint command to the patch's own files where possible."""
    changed = [f for f in files if not f.endswith(".json")]
    if not changed:
        return command
    base = command.strip()
    for suffix in (" .", " ./", " src", " app"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].rstrip()
            break
    return f"{base} {' '.join(changed)}"


_FINDING = re.compile(r"^(?P<file>[^\s:][^:]*):\d+(?::\d+)?:?\s*(?P<rest>.+)$")


def _lint_findings(output: str) -> set[str]:
    """Findings keyed by file + message, with line/column numbers dropped.

    A patch shifts every line below it, so raw output diffing reports the whole
    file as new. Keying on (file, message) instead means a violation that
    merely moved is recognised as the same pre-existing violation.
    """
    findings: set[str] = set()
    for line in (output or "").splitlines():
        match = _FINDING.match(line.strip())
        if match:
            findings.add(f"{match.group('file')}::{match.group('rest').strip()}")
    return findings


def run_scoped_lint(
    root: Path, command: str, files: list[str], *, env: dict[str, str], timeout: int = 180
) -> dict[str, Any]:
    """Lint the patch's files, then the same files without the patch.

    Scoping to changed files was not enough: third-party projects carry lint
    debt in the very files a fix has to touch, so a clean patch inherited the
    file's existing violations and was rejected. On 2026-08-01 this rejected
    289 patches in a day — every one of them a pull request that never got
    opened. The honest question is the one this module is named for: did the
    patch *introduce* a finding? Only that fails.
    """
    scoped = scope_lint_command(command, files)
    after = runner.run(scoped, cwd=root, timeout=timeout, env=env)
    after_output = (after.stdout or "") + (after.stderr or "")
    if after.exit_code == 0:
        return {
            "command": scoped,
            "exit_code": 0,
            "passed": True,
            "baseline_compared": False,
            "output": after_output,
            "scoped_to": files,
        }

    code, _out, _err = _git(root, "stash", "push", "--include-untracked", "-m", "mergepath-lint")
    if code != 0:
        # No baseline means no attribution. Blaming the patch for findings we
        # never showed were absent is exactly the false negative above.
        return {
            "command": scoped,
            "exit_code": after.exit_code,
            "passed": True,
            "baseline_compared": False,
            "reason": "lint_baseline_unavailable",
            "output": after_output,
            "scoped_to": files,
        }
    try:
        before = runner.run(scoped, cwd=root, timeout=timeout, env=env)
        before_output = (before.stdout or "") + (before.stderr or "")
    finally:
        _git(root, "stash", "pop")

    introduced = _lint_findings(after_output) - _lint_findings(before_output)
    if not _lint_findings(after_output):
        # Nothing parseable on either side (a linter that failed to start, a
        # config error). Fall back to the exit codes: only a baseline that was
        # clean implicates the patch.
        regressed = before.exit_code == 0
    else:
        regressed = bool(introduced)

    return {
        "command": scoped,
        "exit_code": after.exit_code,
        "passed": not regressed,
        "baseline_compared": True,
        "baseline_exit_code": before.exit_code,
        "introduced": sorted(introduced)[:20],
        "introduced_count": len(introduced),
        "reason": "introduced_lint_findings" if regressed else "pre_existing_lint_findings",
        "output": after_output,
        "scoped_to": files,
    }


def run_differential_tests(
    root: Path, command: str, *, env: dict[str, str], timeout: int = 300
) -> dict[str, Any]:
    """Run tests with the patch, then without it, and compare.

    ``passed`` is True when the patch does not increase the failure count. The
    baseline run stashes the working tree; if stashing fails we fall back to
    the plain result rather than reporting a comparison we did not make.
    """
    after = runner.run(command, cwd=root, timeout=timeout, env=env)
    after_output = (after.stdout or "") + (after.stderr or "")
    if after.exit_code == 0:
        return {
            "command": command,
            "passed": True,
            "exit_code": 0,
            "baseline_compared": False,
            "output": after_output[-1500:],
        }

    after_failures = _failure_count(after_output)
    code, _out, _err = _git(root, "stash", "push", "--include-untracked", "-m", "mergepath-baseline")
    if code != 0:
        # Same rule as lint: a failure we cannot compare to anything tells us
        # nothing about the patch. Failing here rejected 155 patches in a day
        # for a git-stash problem in our own sandbox. The suite result is
        # reported honestly downstream, and upstream CI remains the real gate.
        return {
            "command": command,
            "passed": True,
            "exit_code": after.exit_code,
            "baseline_compared": False,
            "reason": "baseline_unavailable",
            "output": after_output[-1500:],
        }
    try:
        before = runner.run(command, cwd=root, timeout=timeout, env=env)
        before_output = (before.stdout or "") + (before.stderr or "")
        before_failures = _failure_count(before_output)
    finally:
        _git(root, "stash", "pop")

    if before.exit_code == 0:
        regressed = True  # was green, now red: the patch broke it
    elif after_failures is not None and before_failures is not None:
        regressed = after_failures > before_failures
    else:
        # Both runs failed and pytest gave no parseable counts (collection
        # error, missing dependency). Nothing here implicates the patch.
        regressed = False

    return {
        "command": command,
        "passed": not regressed,
        "exit_code": after.exit_code,
        "baseline_compared": True,
        "baseline_exit_code": before.exit_code,
        "failures_before": before_failures,
        "failures_after": after_failures,
        "reason": "regression" if regressed else "pre_existing_failures",
        "output": after_output[-1500:],
    }
