"""Pipeline orchestrator — state machine driver.

`run_pipeline_sync(run_id)` is the single entry point. It loads the run,
fans out by `kind`, executes the stages, persists state at each step, and
emits log events. Cancellation is honored at the start of every stage.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic

from sqlalchemy.orm.exc import StaleDataError

from app.db.models import (
    Issue,
    PipelineRun,
    Repository,
    User,
)
from app.db.session import session_scope
from app.log_bus import emit_log
from app.pipeline.stages import (
    ENGAGEMENT_STAGES,
    ISSUE_FIX_STAGES,
    NO_BRAINER_STAGES,
    ONBOARDING_STAGES,
)
from app.services.github_client import GitHubClient
from app.utils.logging import get_logger

_log = get_logger(__name__)


class _Cancelled(Exception):
    pass


_TERMINAL_STATUSES = {"succeeded", "failed", "abandoned", "cancelled"}


def run_pipeline_sync(run_id: int) -> None:
    """Top-level driver. Catches any exception and marks the run failed."""
    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if not run:
            _log.warning("run %s not found", run_id)
            return
        # Guard: never re-execute a run that has already reached a terminal
        # state. Stops compute drain when stale ARQ jobs land on worker boot
        # (each replay otherwise re-ran the whole pipeline).
        if run.status in _TERMINAL_STATUSES:
            _log.info("run %s already %s; skipping re-execution", run_id, run.status)
            return
        repo = db.query(Repository).filter(Repository.id == run.repo_id).first()
        if not repo:
            run.status = "failed"
            run.error = "repo_missing"
            db.commit()
            return
        if repo.paused:
            run.status = "failed"
            run.error = "repo_paused"
            db.commit()
            return

        run.status = "running"
        run.started_at = datetime.now(UTC)
        run_kind = run.kind
        repo_id = repo.id
        try:
            db.commit()
        except StaleDataError:
            _log.info("run %s disappeared before execution; skipping", run_id)
            return
    finally:
        db.close()

    emit_log(run_id, "info", f"start {run_kind} pipeline", stage=None, meta={"repo": repo_id})

    try:
        if run_kind in ("onboarding", "rescan"):
            _execute_stages(run_id, repo_id, ONBOARDING_STAGES, _onboarding_stage)
        elif run_kind == "engagement":
            _execute_stages(run_id, repo_id, ENGAGEMENT_STAGES, _engagement_stage)
        elif run_kind == "issue_fix":
            _execute_stages(run_id, repo_id, ISSUE_FIX_STAGES, _issue_fix_stage)
        elif run_kind == "no_brainer_fix":
            _execute_stages(run_id, repo_id, NO_BRAINER_STAGES, _no_brainer_stage)
        else:
            raise ValueError(f"unknown kind: {run_kind}")
    except _Cancelled:
        _terminal(run_id, "cancelled", message="cancelled by user")
        return
    except _Abandon as exc:
        _terminal(run_id, "abandoned", abandon_reason=str(exc), message=str(exc))
        return
    except Exception as exc:
        _log.exception("pipeline failed: %s", exc)
        _terminal(run_id, "failed", error=str(exc), message=f"failed: {exc}")
        return

    _terminal(run_id, "succeeded", message="pipeline complete")


class _Abandon(Exception):
    """Raised when a stage decides to stop the run (e.g. low repro confidence)."""


# -- stage runner ----------------------------------------------------------


def _check_cancel(run_id: int) -> None:
    db = session_scope()
    try:
        r = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if r and r.cancel_requested:
            raise _Cancelled()
    finally:
        db.close()


def _set_stage(run_id: int, stage: str) -> None:
    db = session_scope()
    try:
        r = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if r:
            r.stage = stage
            db.commit()
    finally:
        db.close()


def _execute_stages(
    run_id: int,
    repo_id: int,
    stages: list[str],
    handler: Callable[[int, int, str], None],
) -> None:
    for stage in stages:
        if stage == "done":
            break
        _check_cancel(run_id)
        _set_stage(run_id, stage)
        started = monotonic()
        emit_log(run_id, "info", f"stage started: {stage}", stage=stage)
        try:
            handler(run_id, repo_id, stage)
        except Exception as exc:
            emit_log(
                run_id,
                "error",
                f"stage failed: {stage} ({type(exc).__name__})",
                stage=stage,
                meta={"duration_ms": round((monotonic() - started) * 1000)},
            )
            raise
        emit_log(
            run_id,
            "info",
            f"stage completed: {stage}",
            stage=stage,
            meta={"duration_ms": round((monotonic() - started) * 1000)},
        )


def _terminal(run_id: int, status: str, *, error: str | None = None, abandon_reason: str | None = None, message: str = "") -> None:
    db = session_scope()
    try:
        r = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if not r:
            return
        r.status = status
        r.finished_at = datetime.now(UTC)
        if error:
            r.error = error
        if abandon_reason:
            r.abandon_reason = abandon_reason
        stage = r.stage
        db.commit()
    finally:
        db.close()
    if message:
        emit_log(run_id, "info" if status == "succeeded" else "warn", message, stage=stage)


def _abandon_issue(issue_id: int, reason: str) -> None:
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        if issue:
            issue.status = "abandoned"
            issue.abandon_reason = reason
            db.commit()
    finally:
        db.close()


# -- handlers --------------------------------------------------------------


def _onboarding_stage(run_id: int, repo_id: int, stage: str) -> None:
    """Dispatch one onboarding stage."""
    from app.services import (
        code_mapper,
        engagement_poller,
        health_scorer,
        issue_scorer,
        no_brainer_scanner,
        pr_pattern_analyzer,
        profiler,
        repo_understanding,
    )

    if stage == "fetch_metadata":
        health_scorer.refresh_metadata(repo_id, run_id)
    elif stage == "score_health":
        health_scorer.score(repo_id, run_id)
    elif stage == "fetch_profile":
        profiler.profile(repo_id, run_id)
    elif stage == "build_code_map":
        code_mapper.build(repo_id, run_id)
    elif stage == "analyze_pr_patterns":
        pr_pattern_analyzer.analyze(repo_id, run_id)
    elif stage == "scan_no_brainers":
        no_brainer_scanner.scan(repo_id, run_id)
    elif stage == "detect_issues":
        issue_scorer.detect(repo_id, run_id)
    elif stage == "build_repo_understanding":
        repo_understanding.build(repo_id, run_id)
    elif stage == "kickoff_engagement":
        engagement_poller.kickoff_for_repo(repo_id, run_id)


def _engagement_stage(run_id: int, repo_id: int, stage: str) -> None:
    """Comment-first contact pipeline: reproduce → post first-contact comment →
    move the issue to `commented`. No code is written here. See
    build_docs/policies/engagement_voice.md and specs/02."""
    from app.services import comment_planner, issue_investigation, issue_preflight, repro_engine

    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        issue_id = run.issue_id if run else None
    finally:
        db.close()

    if issue_id is None:
        raise _Abandon("no issue attached to engagement run")

    if stage == "reproduce":
        db = session_scope()
        try:
            repo = db.query(Repository).filter(Repository.id == repo_id).first()
            issue = db.query(Issue).filter(Issue.id == issue_id).first()
            if not repo or not issue:
                raise _Abandon("preflight_missing_repo_or_issue")
            user = db.query(User).filter(User.id == repo.user_id).first()
            gh = GitHubClient.for_user(user)
            decision = issue_preflight.preflight_issue(
                db,
                repo=repo,
                issue=issue,
                gh=gh,
                our_logins=issue_preflight.user_logins(db, gh),
                run_id=run_id,
            )
            if not decision.ok:
                raise _Abandon(decision.reason or "issue_preflight_failed")
        finally:
            db.close()
        ok = repro_engine.run(repo_id, issue_id, run_id)
        if not ok:
            raise _Abandon("repro_confidence_below_threshold")
    elif stage == "investigate_issue":
        ok = issue_investigation.build(repo_id, issue_id, run_id)
        if not ok:
            raise _Abandon("issue_investigation_decision_skip")
    elif stage == "first_comment":
        posted = comment_planner.run_first_contact(repo_id, issue_id, run_id)
        if not posted:
            # No comment went out (low confidence, validation failed, GH error).
            # Stop retrying this candidate until a rescan rediscovers it.
            _abandon_issue(issue_id, "first_contact_comment_not_posted")
            raise _Abandon("first_contact_comment_not_posted")
    elif stage == "mark_commented":
        db = session_scope()
        try:
            issue = db.query(Issue).filter(Issue.id == issue_id).first()
            if issue:
                issue.status = "commented"
                db.commit()
            emit_log(run_id, "info", "issue marked commented; awaiting maintainer signal", stage="mark_commented")
        finally:
            db.close()


def _issue_fix_stage(run_id: int, repo_id: int, stage: str) -> None:
    from app.services import (
        codex_pipeline,
        comment_planner,
        git_ops,
        guardrails,
        pr_writer,
        repro_engine,
        traction_scorer,
        validator,
    )

    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        issue_id = run.issue_id if run else None
    finally:
        db.close()

    if issue_id is None:
        raise _Abandon("no issue attached to issue_fix run")

    if stage == "reproduce":
        # Gate: the fix pipeline only runs on issues that got a maintainer
        # signal (or were fast-tracked). See build_docs/policies/engagement_voice.md.
        db = session_scope()
        try:
            issue = db.query(Issue).filter(Issue.id == issue_id).first()
            issue_status = issue.status if issue else None
        finally:
            db.close()
        if issue_status not in ("engaged", "fixing", "pr_open", "abandoned", "failed"):
            raise _Abandon(f"issue_not_engaged:{issue_status}")
        ok = repro_engine.run(repo_id, issue_id, run_id)
        if not ok:
            raise _Abandon("repro_confidence_below_threshold")
    elif stage == "plan_fix":
        codex_pipeline.plan(repo_id, issue_id, run_id)
    elif stage == "generate_patch":
        codex_pipeline.patch(repo_id, issue_id, run_id)
    elif stage == "validate":
        validator.run(repo_id, issue_id, run_id)
    elif stage == "guardrail":
        ok, reason = guardrails.check_for_issue(repo_id, issue_id, run_id)
        if not ok:
            raise _Abandon(f"guardrail:{reason}")
    elif stage == "push_branch":
        git_ops.push_for_issue(repo_id, issue_id, run_id)
    elif stage == "post_comment":
        comment_planner.run(repo_id, issue_id, run_id)
    elif stage == "open_pr":
        pr_writer.open_for_issue(repo_id, issue_id, run_id)
    elif stage == "schedule_traction":
        traction_scorer.schedule_initial(repo_id, issue_id=issue_id)


def _no_brainer_stage(run_id: int, repo_id: int, stage: str) -> None:
    from app.services import codex_pipeline, git_ops, guardrails, pr_writer, traction_scorer

    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        nb_id = run.no_brainer_id if run else None
    finally:
        db.close()
    if nb_id is None:
        raise _Abandon("no_brainer_id missing")

    if stage == "prepare":
        codex_pipeline.prepare_no_brainer(repo_id, nb_id, run_id)
    elif stage == "generate_patch":
        codex_pipeline.patch_no_brainer(repo_id, nb_id, run_id)
    elif stage == "guardrail":
        ok, reason = guardrails.check_for_no_brainer(repo_id, nb_id, run_id)
        if not ok:
            raise _Abandon(f"guardrail:{reason}")
    elif stage == "push_branch":
        git_ops.push_for_no_brainer(repo_id, nb_id, run_id)
    elif stage == "open_pr":
        pr_writer.open_for_no_brainer(repo_id, nb_id, run_id)
    elif stage == "schedule_traction":
        traction_scorer.schedule_initial(repo_id, no_brainer_id=nb_id)
