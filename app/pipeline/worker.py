"""ARQ worker entry. Run with::

    arq app.pipeline.worker.WorkerSettings

If ARQ is not installed in the environment, the worker is unused — runs
fall back to inline threaded execution from `app.pipeline.queue`.
"""

from __future__ import annotations

from app.config import settings


def _install_sigterm_child_cleanup() -> None:
    """WP2 / spec 02: on SIGTERM, reap child subprocesses before exiting.

    Codex and git run as direct children; without this, an external kill
    (systemd stop, OOM sibling, deploy) orphans them mid-write.  The handler
    signals the whole process group, then re-raises the default behaviour so
    ARQ's own shutdown proceeds.
    """
    import contextlib
    import os
    import signal

    def _handler(signum: int, frame: object) -> None:
        with contextlib.suppress(Exception):
            os.killpg(os.getpgid(0), signal.SIGTERM)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)

    with contextlib.suppress(ValueError):  # non-main thread: leave default
        signal.signal(signal.SIGTERM, _handler)


async def startup(ctx: dict) -> None:
    from app.services.operations_health import record_worker_heartbeat_sync
    from app.services.pipeline_maintenance import recover_stale_pipeline_runs_sync

    _install_sigterm_child_cleanup()
    recovery = recover_stale_pipeline_runs_sync(startup=True)
    record_worker_heartbeat_sync({"startup_recovery": recovery})


async def shutdown(ctx: dict) -> None:
    pass


try:
    from arq import func  # type: ignore
    from arq.connections import RedisSettings  # type: ignore
    from arq.cron import cron  # type: ignore

    from app.pipeline.discovery_worker import discover_repos
    from app.pipeline.queue import run_pipeline_arq
    from app.pipeline.traction_worker import poll_traction
    from app.services.autonomy_doctor import autonomy_doctor_job
    from app.services.db_retention import prune_events_job
    from app.services.discussion_engager import run_discussion_engager
    from app.services.engagement_poller import auto_kickoff_engagement, poll_engagement
    from app.services.engagement_results import sync_engagement_results
    from app.services.event_ingress import poll_event_ingress_job
    from app.services.operations_health import record_worker_heartbeat
    from app.services.outcome_observer import sync_outcome_observer
    from app.services.pipeline_maintenance import maintain_working_pool
    from app.services.style_learner import propose_style_policy_job

    async def run_action_executor_job(ctx: dict) -> dict:
        """Drain the outbox. Runs in its own process so it can never queue
        behind contribution work — the starvation that produced whole hours of
        zero output."""
        from app.pipeline.queue import offload
        from app.services.action_executor import drain_outbox_sync

        return await offload(drain_outbox_sync)

    class WorkerSettings:
        functions = [
            # A contribution run's stage budget reaches ~2700s; arq's default
            # job_timeout is 300s, so runs were cancelled and re-enqueued up to
            # five times each, saturating every slot. With all slots busy arq
            # starts NO jobs at all — including the crons — which is why output
            # went to zero for hours and then arrived in a burst.
            func(run_pipeline_arq, timeout=3600, max_tries=1),
            poll_traction, discover_repos,
            poll_engagement, run_discussion_engager, auto_kickoff_engagement,
            sync_engagement_results, record_worker_heartbeat, maintain_working_pool,
            sync_outcome_observer, poll_event_ingress_job, propose_style_policy_job,
            autonomy_doctor_job,
        ]
        on_startup = startup
        on_shutdown = shutdown
        redis_settings = RedisSettings.from_dsn(settings.redis_url)
        # Must stay strictly greater than the maximum number of simultaneously
        # dispatched pipeline jobs, or the crons are starved of slots. Real
        # work concurrency is bounded by max_inflight_contributions and
        # max_inflight_per_repo in contribution_scheduler, not by this number.
        max_jobs = settings.max_concurrent_runs + settings.max_inflight_contributions
        cron_jobs = [
            # 4x/day: the repo pool is the other half of the food supply.
            cron(discover_repos, hour={3, 9, 15, 21}, minute={0}, run_at_startup=False),
            cron(poll_engagement, hour={1, 7, 13, 19}, minute={0}, run_at_startup=False),
            cron(run_discussion_engager, hour={3, 15}, minute={30}, run_at_startup=False),
            cron(
                sync_engagement_results,
                minute=set(range(4, 60, 5)),
                run_at_startup=True,
            ),
            # Mention/reply trigger: the only usable ingress for repos we
            # do not own. Frequent because maintainer replies are the signal
            # the whole follow-through chain depends on.
            cron(
                poll_event_ingress_job,
                minute=set(range(0, 60, 5)),
                run_at_startup=True,
            ),
            # Hourly, not every 15 min: each sweep re-reads every tracked
            # thread, and at 30 volume-mode repos the 15-min cadence alone
            # can exhaust the GitHub REST quota (observed 2026-07-31).
            cron(
                sync_outcome_observer,
                minute={9},
                run_at_startup=False,
            ),
            # Nightly: learn from graded outcomes. Emits shadow policy only;
            # promotion to active always requires a human.
            cron(propose_style_policy_job, hour={4}, minute={15}, run_at_startup=False),
            cron(record_worker_heartbeat, minute=set(range(60)), run_at_startup=True),
            cron(
                maintain_working_pool,
                minute={2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57},
                run_at_startup=True,
            ),
            # Candidate screening runs every minute; expensive work remains
            # bounded by worker concurrency and comment safety gates.
            cron(
                auto_kickoff_engagement,
                minute=set(range(60)),
                run_at_startup=True,
            ),
        ]

    class OutboxWorkerSettings:
        """Second process, separate queue: the send path always has a slot.

        One send per minute = 60/hour, inside GitHub's ~80/hour secondary
        ceiling and far above the north star's daily need.
        """

        functions = [run_action_executor_job, autonomy_doctor_job, prune_events_job]
        redis_settings = RedisSettings.from_dsn(settings.redis_url)
        queue_name = "mergepath:outbox"
        max_jobs = 2
        cron_jobs = [
            cron(run_action_executor_job, minute=set(range(60)), run_at_startup=True),
            # The hourly whole-system self-check lives here, not on the main
            # worker: the watchdog has to run precisely when the main worker is
            # in trouble, so it must not share that worker's job slots.
            cron(autonomy_doctor_job, minute={7}, run_at_startup=True),
            # Observation-log retention. Hourly rather than daily: one sweep is
            # bounded at 20k rows, and the backlog it drains was six figures.
            cron(prune_events_job, minute={23}, run_at_startup=True),
        ]


except Exception:  # pragma: no cover
    class WorkerSettings:  # type: ignore
        functions: list = []

    class OutboxWorkerSettings:  # type: ignore
        functions: list = []
