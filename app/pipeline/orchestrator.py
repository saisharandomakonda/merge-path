"""Pipeline orchestrator — state machine driver.

`run_pipeline_sync(run_id)` is the single entry point. It loads the run,
fans out by `kind`, executes the stages, persists state at each step, and
emits log events. Cancellation is honored at the start of every stage.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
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
    CONTRIBUTION_STAGES,
    ISSUE_FIX_STAGES,
    NO_BRAINER_STAGES,
    ONBOARDING_STAGES,
    STAGE_TIMEOUTS_SECONDS,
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

        run_kind = run.kind
        repo_id = repo.id
        # Claim the run atomically. The read-then-write above is racy: a
        # replayed ARQ job, a retry sweep and the inline fallback can all reach
        # this line for the same run, and each copy would clone the repo and
        # invoke Codex again on work already in flight. The conditional UPDATE
        # lets exactly one caller move `pending` -> `running`; the losers stop
        # here instead of duplicating an entire pipeline.
        claimed = (
            db.query(PipelineRun)
            .filter(
                PipelineRun.id == run_id,
                PipelineRun.status.in_(("pending", "failed")),
            )
            .update(
                {"status": "running", "started_at": datetime.now(UTC)},
                synchronize_session=False,
            )
        )
        if not claimed:
            db.rollback()
            _log.info("run %s already claimed elsewhere; skipping", run_id)
            return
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
        elif run_kind in {"contribution", "engagement"}:
            _execute_stages(run_id, repo_id, CONTRIBUTION_STAGES, _contribution_stage)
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


class StageTimeoutError(RuntimeError):
    """A stage exceeded its hard wall-clock limit (WP2, spec 02)."""


_DEFAULT_STAGE_TIMEOUT_SECONDS = 300
_CANCEL_POLL_SECONDS = 2.0


def _run_stage_with_timeout(run_id: int, stage: str, fn: Callable[[], None]) -> None:
    """Run one stage under its hard timeout, polling cancel at safe points.

    The stage body runs in a worker thread; the poll loop re-checks the run's
    cancel flag every couple of seconds so a Stop pressed mid-stage is honored
    without every stage needing its own checkpoints.  On timeout the executor
    is abandoned without waiting — inner subprocess timeouts reap real work,
    and the run is terminal either way.
    """
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as _FutureTimeout

    limit = STAGE_TIMEOUTS_SECONDS.get(stage, _DEFAULT_STAGE_TIMEOUT_SECONDS)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"stage-{stage}")
    future = executor.submit(fn)
    waited = 0.0
    try:
        while True:
            try:
                future.result(timeout=min(_CANCEL_POLL_SECONDS, max(limit - waited, 0.01)))
                return
            except _FutureTimeout:
                waited += _CANCEL_POLL_SECONDS
                _check_cancel(run_id)
                if waited >= limit:
                    raise StageTimeoutError(f"stage {stage} exceeded {limit}s hard timeout") from None
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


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
            _run_stage_with_timeout(run_id, stage, partial(handler, run_id, repo_id, stage))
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


_MAX_RUN_ATTEMPTS = 3
_TRANSIENT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "connection",
    "reset",
    "temporarily",
    "502",
    "503",
    "504",
    "rate limit",
    "429",
)


def _schedule_retry_or_dead_letter(r: PipelineRun) -> None:
    """WP2 DLQ: transient failures back off and retry; the rest dead-letter.

    The retry sweep in pipeline_maintenance re-dispatches runs whose
    ``next_retry_at`` has passed. Exhausted or non-transient failures are
    flagged ``dead_lettered`` so operations health can surface them instead
    of the queue silently shrinking.
    """
    from datetime import timedelta

    r.attempt_count += 1
    text = (r.error or "").lower()
    transient = any(marker in text for marker in _TRANSIENT_ERROR_MARKERS)
    if transient and r.attempt_count < _MAX_RUN_ATTEMPTS:
        backoff_minutes = 5 * 2 ** (r.attempt_count - 1)
        r.next_retry_at = datetime.now(UTC) + timedelta(minutes=backoff_minutes)
    else:
        r.dead_lettered = True
        r.next_retry_at = None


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
        if status == "failed":
            _schedule_retry_or_dead_letter(r)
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


def _contribution_stage(run_id: int, repo_id: int, stage: str) -> None:
    """Prepare a local evidence-backed contribution proposal, never a comment."""
    from app.services import (
        codex_pipeline,
        contribution_decider,
        contribution_proposer,
        git_ops,
        guardrails,
        independent_review,
        issue_investigation,
        issue_preflight,
        pr_writer,
        repro_engine,
        validator,
    )

    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        issue_id = run.issue_id if run else None
    finally:
        db.close()

    if issue_id is None:
        raise _Abandon("no issue attached to contribution run")

    if stage == "preflight":
        db = session_scope()
        try:
            repo = db.query(Repository).filter(Repository.id == repo_id).first()
            issue = db.query(Issue).filter(Issue.id == issue_id).first()
            if not repo or not issue:
                raise _Abandon("preflight_missing_repo_or_issue")
            user = db.query(User).filter(User.id == repo.user_id).first()
            gh = GitHubClient.for_user(user)
            preflight_decision = issue_preflight.preflight_issue(
                db,
                repo=repo,
                issue=issue,
                gh=gh,
                our_logins=issue_preflight.user_logins(db, gh),
                run_id=run_id,
            )
            if not preflight_decision.ok:
                raise _Abandon(preflight_decision.reason or "issue_preflight_failed")
        finally:
            db.close()
    elif stage == "reproduce":
        # A failed reproduction is evidence for a later silent skip or one
        # question; it is not permission to manufacture a first comment.
        repro_engine.run(repo_id, issue_id, run_id)
    elif stage == "investigate_issue":
        issue_investigation.build(repo_id, issue_id, run_id)
    elif stage == "decide_contribution_path":
        db = session_scope()
        try:
            contribution_decision = contribution_decider.decide_for_run(db, run_id=run_id)
            db.commit()
            emit_log(
                run_id,
                "info",
                f"contribution path: {contribution_decision.path}",
                stage=stage,
            )
        finally:
            db.close()
    else:
        db = session_scope()
        try:
            saved_decision = contribution_decider.current_decision(db, run_id=run_id)
            if saved_decision is None:
                raise _Abandon("contribution_path_not_selected")
            if saved_decision.path != "contribute":
                if stage == "draft_proposal":
                    contribution_proposer.prepare_proposal(db, run_id=run_id)
                    db.commit()
                elif stage == "independent_review":
                    proposal = contribution_proposer.prepare_proposal(db, run_id=run_id)
                    independent_review.review_proposal(db, proposal_id=proposal.id)
                    db.commit()
                else:
                    emit_log(
                        run_id,
                        "info",
                        f"skipped {stage}: path={saved_decision.path}",
                        stage=stage,
                    )
                return
        finally:
            db.close()

        if stage == "plan_fix":
            codex_pipeline.plan(repo_id, issue_id, run_id)
        elif stage == "generate_patch":
            codex_pipeline.patch(repo_id, issue_id, run_id)
        elif stage == "validate":
            validator.run(repo_id, issue_id, run_id)
        elif stage == "guardrail":
            ok, reason = guardrails.check_for_issue(repo_id, issue_id, run_id)
            if not ok:
                db = session_scope()
                try:
                    contribution_decider.downgrade_to_silent_skip(
                        db, run_id=run_id, reason=f"guardrail:{reason}"
                    )
                    db.commit()
                finally:
                    db.close()
        elif stage == "prepare_branch":
            git_ops.prepare_for_issue(repo_id, issue_id, run_id)
        elif stage == "draft_proposal":
            pr_writer.draft_for_issue(repo_id, issue_id, run_id)
            db = session_scope()
            try:
                proposal = contribution_proposer.prepare_proposal(db, run_id=run_id)
                issue = db.get(Issue, issue_id)
                if issue is not None and proposal.action_type != "silent_skip":
                    issue.status = "proposal_ready"
                db.commit()
            finally:
                db.close()
        elif stage == "independent_review":
            db = session_scope()
            try:
                proposal = contribution_proposer.prepare_proposal(db, run_id=run_id)
                review_status = independent_review.review_proposal(db, proposal_id=proposal.id)
                issue = db.get(Issue, issue_id)
                if issue is not None and proposal.action_type != "silent_skip":
                    issue.status = "review_ready" if review_status in {"allowed", "human_review"} else "proposal_blocked"
                db.commit()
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
