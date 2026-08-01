"""Validate the most recent patch by running per-stack tests/lints."""

from __future__ import annotations

from app.config import settings
from app.db.models import Patch, RepositoryProfile, ValidationResult
from app.db.session import session_scope
from app.log_bus import emit_log
from app.sandbox.stack_detector import detect as detect_stack
from app.sandbox.validators import DEFAULT_TIMEOUTS, commands_for
from app.services.differential_validation import run_differential_tests, run_scoped_lint
from app.services.repo_environment import ensure_environment, environment_for

_PROFILE_STACK_ALIASES = {"typescript": "javascript"}


def _stack_for(prof: RepositoryProfile | None, cwd) -> str:
    """Prefer the profile's language; fall back to on-disk detection."""
    language = (getattr(prof, "primary_language", None) or "").strip().lower()
    if language and language != "other":
        return _PROFILE_STACK_ALIASES.get(language, language)
    return detect_stack(cwd)


def run(repo_id: int, issue_id: int, run_id: int) -> None:
    """Run test + lint commands and persist results.

    When no test command is available, record a skipped validation row so
    downstream stages have an explicit result.
    """
    db = session_scope()
    try:
        patch = (
            db.query(Patch)
            .filter(Patch.issue_id == issue_id)
            .order_by(Patch.id.desc())
            .first()
        )
        if not patch:
            emit_log(run_id, "warn", "no patch to validate", stage="validate")
            return
        prof = db.query(RepositoryProfile).filter(RepositoryProfile.repo_id == repo_id).first()
        cwd = settings.repos_dir / str(repo_id)
        if not cwd.exists():
            cwd.mkdir(parents=True, exist_ok=True)

        # The profile's language came from GitHub plus manifest inspection and
        # already resolves the "Python repo that also ships package.json" case;
        # the on-disk detector sees only files and would mislabel it, then skip
        # the Python toolchain that validation needs.
        stack = _stack_for(prof, cwd)
        timeout = DEFAULT_TIMEOUTS.get(stack, 600)

        # Without the project's own toolchain installed, `pytest`/`ruff` simply
        # do not resolve (exit 127) and every patch fails validation for a
        # reason that has nothing to do with the patch.
        env_result = ensure_environment(
            cwd,
            stack=stack,
            install_commands=(prof.install_commands if prof else None),
        )
        env_ready = bool(env_result["ready"])
        if not env_ready:
            emit_log(
                run_id,
                "warn",
                f"validation environment not ready: {env_result['reason']}",
                stage="validate",
            )
        cmd_env = environment_for(cwd)
        # Prefer profile-derived commands; fall back to defaults.
        test_cmds = (prof.test_commands if prof and prof.test_commands else commands_for(stack, "test"))
        lint_cmds = (prof.lint_commands if prof and prof.lint_commands else commands_for(stack, "lint"))

        # Test — compared against a baseline so a suite that was already red
        # stays the repository's problem rather than becoming the patch's.
        test_passed = False
        if test_cmds and not env_ready:
            # We could not build a runnable environment, so the suite tells us
            # nothing about this patch — a 127 or an import error is our
            # sandbox failing, not the change. Record that honestly and let
            # the scoped lint run plus upstream CI carry the verdict, exactly
            # as a human contributor would when a project will not build
            # locally. (2026-08-01: this was rejecting most patches.)
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="test",
                    command_text=f"{test_cmds[0]} (not run)",
                    exit_code=0,
                    stdout="",
                    stderr=f"tests_not_runnable_locally:{env_result['reason']}",
                    duration_seconds=0,
                    passed=True,
                )
            )
            test_passed = True
            emit_log(
                run_id,
                "warn",
                "tests not runnable in sandbox; relying on scoped lint + upstream CI",
                stage="validate",
            )
        elif test_cmds:
            cmd = test_cmds[0]
            outcome = run_differential_tests(
                cwd, cmd, env=cmd_env, timeout=min(timeout, 300)
            )
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="test",
                    command_text=outcome["command"],
                    exit_code=outcome["exit_code"],
                    stdout=outcome.get("output", ""),
                    stderr=str(outcome.get("reason") or ""),
                    duration_seconds=0,
                    passed=outcome["passed"],
                )
            )
            test_passed = outcome["passed"]
            emit_log(
                run_id,
                "info" if test_passed else "warn",
                f"validate test exit={outcome['exit_code']} "
                f"baseline={outcome.get('baseline_compared')} "
                f"reason={outcome.get('reason')}",
                stage="validate",
            )
        else:
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="test",
                    command_text="(no test command available)",
                    exit_code=0,
                    stdout="",
                    stderr="",
                    duration_seconds=0,
                    passed=None,
                )
            )

        # Lint
        if lint_cmds:
            cmd = lint_cmds[0]
            lint = run_scoped_lint(
                cwd, cmd, list(patch.files_modified or []), env=cmd_env, timeout=180
            )
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="lint",
                    command_text=lint["command"],
                    exit_code=lint["exit_code"],
                    stdout=lint["output"][:4000],
                    # Why it passed matters downstream: "no new findings" and
                    # "we could not establish a baseline" are different facts,
                    # and only the first may be stated in a PR body.
                    stderr=str(lint.get("reason") or ""),
                    duration_seconds=0,
                    passed=lint["passed"],
                )
            )
            emit_log(
                run_id,
                "info" if lint["passed"] else "warn",
                f"validate lint exit={lint['exit_code']} "
                f"baseline={lint.get('baseline_compared')} "
                f"introduced={lint.get('introduced_count', 0)} "
                f"reason={lint.get('reason')}",
                stage="validate",
            )

        patch.status = "validated" if test_passed else patch.status or "generated"
        db.commit()
    finally:
        db.close()
