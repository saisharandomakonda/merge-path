"""Live commentary stream — SSE endpoint at `/api/v1/live`.

Subscribes to the global `live:global` Redis channel, runs every event
through `narrator.narrate`, and forwards the friendly ones to the client.

On connect, replays the last ~40 narratable events from `log_events` so the
page isn't empty.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app.api.auth import current_user
from app.db.models import LogEvent, User
from app.db.session import get_db
from app.services.narrator import _run_context, narrate
from app.utils.redis_client import get_redis

router = APIRouter()


def _replay(db: Session, limit: int = 60) -> list[dict]:
    rows = (
        db.query(LogEvent)
        .order_by(LogEvent.id.desc())
        .limit(limit * 4)  # over-fetch since most rows are filtered
        .all()
    )
    rows.reverse()
    out: list[dict] = []
    ctx_cache: dict[int, dict] = {}
    for r in rows:
        ctx = ctx_cache.get(r.run_id)
        if ctx is None:
            ctx = _run_context(r.run_id)
            ctx_cache[r.run_id] = ctx
        narrated = narrate(
            run_id=r.run_id, stage=r.stage, level=r.level,
            message=r.message, meta=r.meta or {}, ctx=ctx,
        )
        if narrated:
            narrated["ts"] = r.ts.isoformat() if r.ts else None
            narrated["id"] = r.id
            out.append(narrated)
        if len(out) >= limit:
            break
    return out[-limit:]


@router.get("/live/recent")
def live_recent(
    limit: int = 40,
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
) -> dict:
    return {"items": _replay(db, limit=limit)}


@router.get("/live")
async def live_stream(request: Request) -> EventSourceResponse:
    """SSE: replay recent + tail `live:global` indefinitely."""

    async def gen() -> AsyncIterator[dict]:
        # Send a comment first to flush any buffering proxy (Next.js dev
        # server can hold the stream until it sees bytes).
        yield {"comment": "live-stream-open"}

        # 1. Replay recent narratable events on connect.
        db = next(get_db())
        try:
            for ev in _replay(db, limit=40):
                yield {"event": "narration", "data": json.dumps(ev)}
        finally:
            db.close()

        # 2. Subscribe to live:global and narrate fresh events.
        client = get_redis()
        pubsub = None
        try:
            if hasattr(client, "pubsub"):
                pubsub = client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe("live:global")
        except Exception:
            pubsub = None

        ctx_cache: dict[int, dict] = {}
        try:
            while True:
                if await request.is_disconnected():
                    return

                msg = None
                if pubsub is not None:
                    try:
                        msg = pubsub.get_message(timeout=0.5)
                    except Exception:
                        msg = None
                if msg and msg.get("type") == "message":
                    try:
                        raw = json.loads(msg["data"])
                    except Exception:
                        raw = None
                    if isinstance(raw, dict):
                        run_id = int(raw.get("run_id") or 0)
                        ctx = ctx_cache.get(run_id)
                        if ctx is None and run_id:
                            ctx = _run_context(run_id)
                            ctx_cache[run_id] = ctx
                        narrated = narrate(
                            run_id=run_id,
                            stage=raw.get("stage"),
                            level=raw.get("level"),
                            message=raw.get("message"),
                            meta=raw.get("meta") or {},
                            ctx=ctx,
                        )
                        if narrated:
                            narrated["ts"] = raw.get("ts")
                            yield {"event": "narration", "data": json.dumps(narrated)}

                await asyncio.sleep(0.2)
        finally:
            try:
                if pubsub is not None:
                    pubsub.unsubscribe("live:global")
                    pubsub.close()
            except Exception:
                pass

    return EventSourceResponse(
        gen(),
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
        ping=10,
    )
