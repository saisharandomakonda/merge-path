"""Guards on the worker topology.

Every one of these encodes a failure that actually happened in production and
cost whole hours of output. They are cheap, static assertions — no Redis, no
worker — so they fail in CI rather than at 3am on the box.
"""

from __future__ import annotations

import inspect

import pytest

arq = pytest.importorskip("arq")

from app.config import settings  # noqa: E402
from app.pipeline.worker import OutboxWorkerSettings, WorkerSettings  # noqa: E402


def _entry(name: str):
    for item in WorkerSettings.functions:
        coroutine = getattr(item, "coroutine", item)
        if coroutine.__name__ == name:
            return item
    raise AssertionError(f"{name} not registered on WorkerSettings")


def test_pipeline_job_outlives_a_real_contribution_run() -> None:
    """arq's default job_timeout is 300s; a contribution run needs ~2700s.

    Under the default the run was cancelled mid-flight and re-enqueued, so the
    same work occupied several slots at once until nothing was left for the
    crons — including the one that sends to GitHub.
    """
    job = _entry("run_pipeline_arq")
    assert job.timeout_s is not None and job.timeout_s >= 3600
    assert job.max_tries == 1


def test_worker_has_more_slots_than_dispatchable_runs() -> None:
    """Crons need a free slot. With max_jobs at the run ceiling, a full queue
    of contribution work starved every scheduled sweep."""
    assert WorkerSettings.max_jobs > settings.max_inflight_contributions


def test_send_path_runs_in_its_own_queue() -> None:
    """The outbox must never queue behind contribution work."""
    assert OutboxWorkerSettings.queue_name != getattr(WorkerSettings, "queue_name", "arq:queue")
    assert OutboxWorkerSettings.cron_jobs, "outbox worker must drain on a schedule"
    names = {getattr(f, "coroutine", f).__name__ for f in OutboxWorkerSettings.functions}
    assert "run_action_executor_job" in names
    # The main worker must not also send, or the two stack and trip GitHub's
    # secondary rate limit.
    main = {getattr(f, "coroutine", f).__name__ for f in WorkerSettings.functions}
    assert "run_action_executor_job" not in main


def test_watchdog_runs_outside_the_worker_it_watches() -> None:
    """The hourly self-check has to fire exactly when the main worker is in
    trouble, so it cannot compete for that worker's job slots."""
    outbox = {getattr(j.coroutine, "__name__", "") for j in OutboxWorkerSettings.cron_jobs}
    main = {getattr(j.coroutine, "__name__", "") for j in WorkerSettings.cron_jobs}
    assert "autonomy_doctor_job" in outbox
    assert "autonomy_doctor_job" not in main


def test_every_cron_entrypoint_offloads_blocking_work() -> None:
    """Cron bodies are synchronous. Awaited inline they block arq's single
    event loop, so one slow sweep freezes every other cron in the process."""
    offenders = []
    for job in list(WorkerSettings.cron_jobs) + list(OutboxWorkerSettings.cron_jobs):
        coroutine = job.coroutine
        source = inspect.getsource(coroutine)
        if "offload(" not in source:
            offenders.append(coroutine.__name__)
    assert not offenders, f"cron entrypoints block the event loop: {offenders}"
