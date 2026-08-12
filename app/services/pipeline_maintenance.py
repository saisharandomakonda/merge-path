"""Recover stale jobs and keep the active repository pool productive."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import settings
from app.db.models import Issue, PipelineRun, Repository, User
from app.db.session import session_scope
from app.pipeline.queue import enqueue_run
from app.services.operations_health import record_pipeline_maintenance
from app.services.promote_pool import promote_pool_for_user
from app.utils.logging import get_logger

_log = get_logger(__name__)
_ACTIVE_STATUSES = ("pending", "running", "paused")
_ONBOARDING_KINDS = ("onboarding", "rescan")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def recover_stale_pipeline_runs_sync(*, startup: bool = False) -> dict[str, Any]:
    """Terminalize jobs that cannot still be executing.

    A worker restart invalidates every row left in ``running``. Old pending
    rows are also released so their stale ARQ jobs become harmless no-ops.
    """
    db = session_scope()
    try:
        now = _utcnow()
        running_cutoff = now - timedelta(hours=settings.stale_pipeline_run_hours)
        pending_cutoff = now - timedelta(hours=settings.stale_pending_run_hours)
        released: Counter[str] = Counter()
        rows = db.query(PipelineRun).filter(PipelineRun.status.in_(("running", "pending"))).all()
        for run in rows:
            moment = _aware(run.started_at or run.created_at)
            error: str | None = None
            if run.status == "running" and (startup or moment < running_cutoff):
                error = "worker_restart_released" if startup else "stale_pipeline_run_released"
            elif run.status == "pending" and moment < pending_cutoff:
                error = "stale_pending_run_released"
            if error is None:
                continue
            previous_status = run.status
            run.status = "failed"
            run.error = error
            run.finished_at = now
            released[f"{run.kind}:{previous_status}"] += 1
        if released:
            db.commit()
            _log.warning("pipeline recovery released jobs: %s", dict(released))
        return {"released": sum(released.values()), "by_kind": dict(released)}
    finally:
        db.close()


def _has_active_run(db, repo_id: int) -> bool:
    return (
        db.query(PipelineRun)
        .filter(PipelineRun.repo_id == repo_id, PipelineRun.status.in_(_ACTIVE_STATUSES))
        .first()
        is not None
    )


def _has_successful_onboarding(db, repo_id: int) -> bool:
    return (
        db.query(PipelineRun)
        .filter(
            PipelineRun.repo_id == repo_id,
            PipelineRun.kind.in_(_ONBOARDING_KINDS),
            PipelineRun.status == "succeeded",
        )
        .first()
        is not None
    )


def _latest_successful_onboarding_at(db, repo_id: int) -> datetime | None:
    run = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.repo_id == repo_id,
            PipelineRun.kind.in_(_ONBOARDING_KINDS),
            PipelineRun.status == "succeeded",
        )
        .order_by(PipelineRun.finished_at.desc())
        .first()
    )
    return _aware(run.finished_at or run.created_at) if run else None


def retry_due_failed_runs_sync() -> int:
    """WP2 DLQ sweep: re-dispatch transiently failed runs whose backoff expired.

    Dead-lettered runs are never retried automatically — they stay visible for
    the operator. Returns the number of runs re-dispatched.
    """
    from datetime import UTC, datetime

    from app.pipeline.queue import _dispatch

    db = session_scope()
    retried: list[int] = []
    try:
        due = (
            db.query(PipelineRun)
            .filter(
                PipelineRun.status == "failed",
                PipelineRun.dead_lettered.is_(False),
                PipelineRun.next_retry_at.isnot(None),
                PipelineRun.next_retry_at <= datetime.now(UTC),
            )
            .order_by(PipelineRun.next_retry_at.asc())
            .limit(settings.max_concurrent_runs)
            .all()
        )
        for run in due:
            run.status = "pending"
            run.cancel_requested = False
            run.next_retry_at = None
            retried.append(run.id)
        db.commit()
    finally:
        db.close()
    for run_id in retried:
        _dispatch(run_id)
    if retried:
        _log.info("retried %d failed runs: %s", len(retried), retried)
    return len(retried)


def _promote_follow_through_obligations() -> dict[str, Any]:
    """WP3: turn pending maintainer invitations into contribution runs."""
    from app.services.follow_through_promoter import promote_pending_follow_through

    db = session_scope()
    try:
        result = promote_pending_follow_through(db)
        db.commit()
        return result
    except Exception as exc:  # keep maintenance alive; promotion retries next sweep
        _log.warning("follow-through promotion failed: %s", exc)
        return {"promoted": 0, "skipped": 0, "error": type(exc).__name__}
    finally:
        db.close()


def _draft_promise_withdrawals() -> dict[str, Any]:
    """WP4: turn SLA-breached obligations into honest withdrawal proposals."""
    from app.services.promise_withdrawal import draft_withdrawals_for_breached_promises

    db = session_scope()
    try:
        result = draft_withdrawals_for_breached_promises(db)
        db.commit()
        return result
    except Exception as exc:  # keep maintenance alive; retried next sweep
        _log.warning("withdrawal drafting failed: %s", exc)
        return {"drafted": 0, "skipped": 0, "error": type(exc).__name__}
    finally:
        db.close()


def _rotate_working_pool() -> dict[str, Any]:
    """Keep the working pool made of repositories that still have work."""
    from app.services.working_pool import rotate_working_pool

    db = session_scope()
    try:
        user = db.query(User).first()
        if user is None:
            return {"retired": [], "revived": [], "promoted": 0}
        result = rotate_working_pool(db, user)
        db.commit()
        return result
    except Exception as exc:  # keep maintenance alive; rotation retries next sweep
        _log.warning("working pool rotation failed: %s", exc)
        return {"retired": [], "revived": [], "promoted": 0, "error": type(exc).__name__}
    finally:
        db.close()


def _schedule_autonomous_contributions() -> dict[str, Any]:
    """G1: the system picks its own next contribution targets."""
    from app.services.contribution_scheduler import schedule_contributions

    db = session_scope()
    try:
        result = schedule_contributions(db)
        db.commit()
        return result
    except Exception as exc:  # keep maintenance alive; retried next sweep
        _log.warning("contribution scheduling failed: %s", exc)
        return {"scheduled": 0, "error": type(exc).__name__}
    finally:
        db.close()


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) else 0


def _ensure_supply(autonomy: dict[str, Any], *, already_queued: int = 0) -> dict[str, Any]:
    """Never-idle watchdog: if the scheduler starved, replenish immediately.

    An empty candidate pool used to mean hours of silence until the next
    rescan cron. Owner directive: the system must not sit idle — so when a
    sweep schedules nothing and no contribution work is in flight, the stalest
    repos are rescanned right now (bounded, with a per-repo interval floor so
    a persistently dry pool cannot turn into rescan churn).
    """
    if autonomy.get("scheduled", 0) > 0:
        return {"triggered": False, "reason": "scheduler_found_work"}
    if autonomy.get("skipped_backlog"):
        # Saturated, not starving: more supply would not reach GitHub sooner.
        return {"triggered": False, "reason": "send_backlog_saturated"}
    if already_queued > 0:
        return {"triggered": False, "reason": "sweep_already_queued_work"}
    db = session_scope()
    # A rescan is a GitHub read. Blind, every run it queues abandons at
    # preflight — and because the watchdog fires them in one burst, ~150 an
    # hour opened write transactions at the same instant and lost the lock
    # race against real work (2026-08-12: nine runs a minute dying on
    # "database is locked" after the full 30s busy_timeout). Idle is the
    # correct behaviour when there is nothing we are allowed to read.
    from app.services.github_health import credential_ok

    healthy = credential_ok(db)
    # The probe refreshes a cached health row. Commit it now: leaving that
    # write uncommitted holds the write lock for the whole sweep, which is the
    # contention this gate exists to remove.
    db.commit()
    if not healthy:
        db.close()
        return {"triggered": False, "reason": "github_credential_rejected"}
    queued: list[int] = []
    try:
        inflight = (
            db.query(PipelineRun)
            .filter(
                PipelineRun.kind.in_(("contribution", "issue_fix")),
                PipelineRun.status.in_(_ACTIVE_STATUSES),
            )
            .count()
        )
        if inflight > 0:
            return {"triggered": False, "reason": "work_in_flight"}
        now = _utcnow()
        floor = now - timedelta(minutes=settings.supply_rescan_min_interval_minutes)
        backlog_limit = max(settings.max_concurrent_runs * 4, settings.max_concurrent_runs)
        active_runs = (
            db.query(PipelineRun).filter(PipelineRun.status.in_(_ACTIVE_STATUSES)).count()
        )
        capacity = max(0, min(settings.promotion_batch_size, backlog_limit - active_runs))
        if capacity == 0:
            return {"triggered": False, "reason": "backlog_full"}
        repos = (
            db.query(Repository)
            .filter(Repository.paused.is_(False))
            .order_by(Repository.id)
            .all()
        )
        stalest = sorted(
            (r for r in repos if not _has_active_run(db, r.id)),
            key=lambda r: _latest_successful_onboarding_at(db, r.id) or datetime.min.replace(tzinfo=UTC),
        )
        for repo in stalest:
            if len(queued) >= capacity:
                break
            last = _latest_successful_onboarding_at(db, repo.id)
            if last is None:
                continue  # never onboarded: the onboarding path owns this repo
            if last > floor:
                continue
            enqueue_run(db, repo_id=repo.id, kind="rescan")
            queued.append(repo.id)
        db.commit()
    except Exception as exc:  # keep maintenance alive; retried next sweep
        _log.warning("supply watchdog failed: %s", exc)
        return {"triggered": False, "error": type(exc).__name__}
    finally:
        db.close()
    if queued:
        _log.info("supply watchdog queued rescans: %s", queued)
    return {"triggered": bool(queued), "rescans_queued": queued}


def _run_action_executor() -> dict[str, Any]:
    """Judge and enqueue only. Sending belongs to the dedicated outbox worker,
    which owns the single paced path to GitHub."""
    from app.services.action_executor import run_action_executor_prepare as run_action_executor

    db = session_scope()
    try:
        result = run_action_executor(db)
        db.commit()
        return result
    except Exception as exc:  # keep maintenance alive; retried next sweep
        _log.warning("action executor failed: %s", exc)
        return {"enabled": True, "error": type(exc).__name__}
    finally:
        db.close()


def maintain_working_pool_sync() -> dict[str, Any]:
    """Promote, recover, onboard, and rescan in bounded batches."""
    recovery = recover_stale_pipeline_runs_sync()
    retried = retry_due_failed_runs_sync()
    promotion_sweep = _promote_follow_through_obligations()
    withdrawal_sweep = _draft_promise_withdrawals()
    # Rotate before scheduling so a slot freed this sweep can be filled and
    # a newly promoted repo can be scheduled in the same cycle.
    rotation_sweep = _rotate_working_pool()
    autonomy_sweep = _schedule_autonomous_contributions()
    executor_sweep = _run_action_executor()
    db = session_scope()
    try:
        backlog_limit = max(settings.max_concurrent_runs * 4, settings.max_concurrent_runs)
        user = db.query(User).first()
        if user is None:
            result = {
                "recovery": recovery,
                "retried": retried,
                "follow_through": promotion_sweep,
                "withdrawals": withdrawal_sweep,
                "autonomy": autonomy_sweep,
                "rotation": rotation_sweep,
                "executor": executor_sweep,
                "promoted": 0,
                "onboarding_queued": 0,
                "rescans_queued": 0,
                "backlog_limit": backlog_limit,
            }
        else:
            active_runs = (
                db.query(PipelineRun)
                .filter(PipelineRun.status.in_(_ACTIVE_STATUSES))
                .count()
            )
            promotion_capacity = max(0, backlog_limit - active_runs)
            if promotion_capacity > 0:
                try:
                    promotion = promote_pool_for_user(
                        db,
                        user,
                        batch_size=min(settings.promotion_batch_size, promotion_capacity),
                    )
                except Exception as exc:  # keep maintenance alive on GitHub/rate-limit failures
                    _log.warning("working-pool promotion failed: %s", exc)
                    promotion = {
                        "promoted": 0,
                        "skipped": 0,
                        "active": (
                            db.query(Repository)
                            .filter(Repository.paused.is_(False))
                            .count()
                        ),
                    }
            else:
                promotion = {
                    "promoted": 0,
                    "skipped": 0,
                    "active": (
                        db.query(Repository)
                        .filter(Repository.paused.is_(False))
                        .count()
                    ),
                }

            repos = (
                db.query(Repository)
                .filter(Repository.paused.is_(False))
                .order_by(Repository.id)
                .all()
            )
            active_runs = (
                db.query(PipelineRun)
                .filter(PipelineRun.status.in_(_ACTIVE_STATUSES))
                .count()
            )
            # Onboarding and rescan both read GitHub before they do anything.
            # With the credential rejected they only produce doomed runs and
            # the write contention that comes with queuing them in a burst.
            from app.services.github_health import credential_ok

            healthy = credential_ok(db)
            db.commit()  # release the health-cache write lock before the sweep
            queue_capacity = max(0, backlog_limit - active_runs) if healthy else 0
            incomplete_limit = min(settings.onboarding_recovery_batch_size, queue_capacity)
            incomplete_ids = [
                repo.id
                for repo in repos
                if not _has_active_run(db, repo.id) and not _has_successful_onboarding(db, repo.id)
            ][:incomplete_limit]

            onboarding_queued = 0
            for repo_id in incomplete_ids:
                enqueue_run(db, repo_id=repo_id, kind="onboarding")
                onboarding_queued += 1

            rescan_cutoff = _utcnow() - timedelta(hours=settings.repo_rescan_interval_hours)
            rescan_ids: list[int] = []
            rescan_capacity = max(0, backlog_limit - active_runs - onboarding_queued)
            rescan_limit = min(settings.repo_rescan_batch_size, rescan_capacity)
            if onboarding_queued == 0 and rescan_limit > 0:
                for repo in repos:
                    if len(rescan_ids) >= rescan_limit:
                        break
                    if repo.health_verdict not in ("alive", "weak") or _has_active_run(db, repo.id):
                        continue
                    last_success = _latest_successful_onboarding_at(db, repo.id)
                    if last_success is None or last_success > rescan_cutoff:
                        continue
                    eligible = (
                        db.query(Issue)
                        .filter(
                            Issue.repo_id == repo.id,
                            Issue.status == "detected",
                            Issue.eligibility_verdict == "eligible",
                        )
                        .first()
                    )
                    if eligible is None:
                        rescan_ids.append(repo.id)

            for repo_id in rescan_ids:
                enqueue_run(db, repo_id=repo_id, kind="rescan")

            result = {
                "recovery": recovery,
                "retried": retried,
                "follow_through": promotion_sweep,
                "withdrawals": withdrawal_sweep,
                "autonomy": autonomy_sweep,
                "rotation": rotation_sweep,
                "executor": executor_sweep,
                "promoted": promotion.get("promoted", 0),
                "promotion_skipped": promotion.get("skipped", 0),
                "active_repos": promotion.get("active", len(repos)),
                "onboarding_queued": onboarding_queued,
                "rescans_queued": len(rescan_ids),
                "active_pipeline_backlog": active_runs + onboarding_queued + len(rescan_ids),
                "backlog_limit": backlog_limit,
            }
            _log.info("working-pool maintenance: %s", result)
    finally:
        db.close()

    # Never-idle watchdog runs last: only when this whole sweep produced no
    # work at all does it force fresh supply.
    result["supply"] = _ensure_supply(
        autonomy_sweep,
        already_queued=_as_int(result.get("onboarding_queued")) + _as_int(result.get("rescans_queued")),
    )

    record_pipeline_maintenance(result)
    return result


async def maintain_working_pool(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.pipeline.queue import offload

    return await offload(maintain_working_pool_sync)
