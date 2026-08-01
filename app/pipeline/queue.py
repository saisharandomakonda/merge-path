"""Queue helpers — enqueue an ARQ job + persist a `pipeline_runs` row.

If ARQ/Redis aren't reachable we still persist the run row and execute it
inline on a background thread (good enough for local dev + tests).
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings  # noqa: F401  -- ensures env loads
from app.db.models import PipelineRun
from app.utils.logging import get_logger

_log = get_logger(__name__)

# Cron work runs on its own threads, never on the default executor. The default
# pool is sized to the CPU count and is fully occupied by pipeline runs (each
# clone + Codex invocation holds a thread for minutes), so offloading cron work
# there would park the outbox drain behind long-running contribution work — the
# exact starvation that produced hours of zero output.
_CRON_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="cron")


async def offload(fn: Any, *args: Any) -> Any:
    """Run a blocking cron body off the event loop.

    Every cron entrypoint is ``async def`` but calls fully synchronous code.
    Executed directly they block arq's single event loop, so one slow sweep
    stops every other cron — including the one that sends to GitHub.
    """
    return await asyncio.get_running_loop().run_in_executor(_CRON_POOL, fn, *args)


def enqueue_run(
    db: Session,
    *,
    repo_id: int,
    kind: str,
    issue_id: int | None = None,
    no_brainer_id: int | None = None,
) -> int:
    """Insert a `pipeline_runs` row and dispatch.

    Returns the run id. The dispatch tries ARQ first, falls back to a
    threaded inline execution. Either way the row is committed before we
    return.

    Gated by the current operating mode: `issue_fix` and `no_brainer_fix`
    raise `ModeGateError` in `commenting` mode. See `app/services/mode.py`.
    """
    from app.services.mode import assert_kind_allowed  # local: avoid circular

    assert_kind_allowed(kind)

    run = PipelineRun(
        repo_id=repo_id,
        issue_id=issue_id,
        no_brainer_id=no_brainer_id,
        kind=kind,
        status="pending",
    )
    db.add(run)
    db.flush()
    run_id = run.id
    db.commit()

    _dispatch(run_id)
    return run_id


def _dispatch(run_id: int) -> None:
    """Try ARQ first; fall back to threaded inline execution."""
    try:
        import anyio
        from arq import create_pool  # type: ignore
        from arq.connections import RedisSettings  # type: ignore

        # ARQ requires async; we invoke it synchronously via anyio.from_thread
        async def _enq() -> None:
            redis_settings = RedisSettings.from_dsn(settings.redis_url)
            pool = await create_pool(redis_settings)
            try:
                await pool.enqueue_job("run_pipeline_arq", run_id)
            finally:
                await pool.aclose()

        try:
            anyio.from_thread.run(_enq)
            _log.info("queued run_id=%s via ARQ", run_id)
            return
        except Exception:
            anyio.run(_enq)
            _log.info("queued run_id=%s via ARQ", run_id)
            return
    except Exception as exc:
        _log.info("ARQ unavailable (%s); running run_id=%s inline", exc, run_id)
        _run_inline(run_id)


def _run_inline(run_id: int) -> None:
    from app.pipeline.orchestrator import run_pipeline_sync

    t = threading.Thread(target=run_pipeline_sync, args=(run_id,), daemon=True)
    t.start()


# -- ARQ entry --------------------------------------------------------------


async def run_pipeline_arq(ctx: dict[str, Any], run_id: int) -> None:
    """ARQ task wrapper."""
    import asyncio

    from app.pipeline.orchestrator import run_pipeline_sync

    await asyncio.get_running_loop().run_in_executor(None, run_pipeline_sync, run_id)
