"""Validate the most recent patch by running per-stack tests/lints."""

from __future__ import annotations

from app.config import settings
from app.db.models import Patch, RepositoryProfile, ValidationResult
from app.db.session import session_scope
from app.log_bus import emit_log
from app.sandbox.runner import run as run_cmd
from app.sandbox.stack_detector import detect as detect_stack
from app.sandbox.validators import DEFAULT_TIMEOUTS, commands_for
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
        if not env_result["ready"]:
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

        # Test
        test_passed = False
        if test_cmds:
            cmd = test_cmds[0]
            res = run_cmd(cmd, cwd=cwd, timeout=min(timeout, 300), env=cmd_env)
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="test",
                    command_text=cmd,
                    exit_code=res.exit_code,
                    stdout=res.stdout,
                    stderr=res.stderr,
                    duration_seconds=res.duration_seconds,
                    passed=(res.exit_code == 0),
                )
            )
            test_passed = res.exit_code == 0
            emit_log(run_id, "info" if test_passed else "warn",
                     f"validate test cmd='{cmd}' exit={res.exit_code}", stage="validate")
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
            res = run_cmd(cmd, cwd=cwd, timeout=180, env=cmd_env)
            db.add(
                ValidationResult(
                    patch_id=patch.id,
                    command="lint",
                    command_text=cmd,
                    exit_code=res.exit_code,
                    stdout=res.stdout,
                    stderr=res.stderr,
                    duration_seconds=res.duration_seconds,
                    passed=(res.exit_code == 0),
                )
            )

        patch.status = "validated" if test_passed else patch.status or "generated"
        db.commit()
    finally:
        db.close()
