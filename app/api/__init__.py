"""API routers — aggregated under /api/v1."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import (
    activity,
    auth,
    comments,
    discovery,
    issues,
    ledger,
    live,
    metrics,
    nobrainers,
    operations,
    operator,
    outcomes,
    prs,
    pulse,
    repos,
    runs,
    strategy,
)
from app.api import (
    settings as settings_api,
)

api_router = APIRouter()
api_router.include_router(auth.router, tags=["auth"])
api_router.include_router(repos.router, tags=["repos"])
api_router.include_router(issues.router, tags=["issues"])
api_router.include_router(ledger.router, tags=["ledger"])
api_router.include_router(operator.router, tags=["operator"])
api_router.include_router(outcomes.router, tags=["outcomes"])
api_router.include_router(nobrainers.router, tags=["no-brainers"])
api_router.include_router(prs.router, tags=["prs"])
api_router.include_router(runs.router, tags=["runs"])
api_router.include_router(metrics.router, tags=["metrics"])
api_router.include_router(pulse.router, tags=["pulse"])
api_router.include_router(operations.router, tags=["operations"])
api_router.include_router(strategy.router, tags=["strategy"])
api_router.include_router(settings_api.router, tags=["settings"])
api_router.include_router(activity.router, tags=["activity"])
api_router.include_router(discovery.router, tags=["discovery"])
api_router.include_router(live.router, tags=["live"])
api_router.include_router(comments.router, tags=["comments"])
