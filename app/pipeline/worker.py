"""ARQ worker entry. Run with::

    arq app.pipeline.worker.WorkerSettings

If ARQ is not installed in the environment, the worker is unused — runs
fall back to inline threaded execution from `app.pipeline.queue`.
"""

from __future__ import annotations

from app.config import settings


async def startup(ctx: dict) -> None:
    pass


async def shutdown(ctx: dict) -> None:
    pass


try:
    from arq.connections import RedisSettings  # type: ignore
    from arq.cron import cron  # type: ignore

    from app.pipeline.discovery_worker import discover_repos
    from app.pipeline.queue import run_pipeline_arq
    from app.pipeline.traction_worker import poll_traction
    from app.services.discussion_engager import run_discussion_engager
    from app.services.engagement_poller import poll_engagement

    class WorkerSettings:
        functions = [
            run_pipeline_arq, poll_traction, discover_repos,
            poll_engagement, run_discussion_engager,
        ]
        on_startup = startup
        on_shutdown = shutdown
        redis_settings = RedisSettings.from_dsn(settings.redis_url)
        max_jobs = settings.max_concurrent_runs
        cron_jobs = [
            cron(discover_repos, hour={9}, minute={0}, run_at_startup=False),
            cron(poll_engagement, hour={1, 7, 13, 19}, minute={0}, run_at_startup=False),
            cron(run_discussion_engager, hour={3, 15}, minute={30}, run_at_startup=False),
        ]

except Exception:  # pragma: no cover
    class WorkerSettings:  # type: ignore
        functions: list = []
