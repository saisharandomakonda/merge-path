"""Periodic discovery — fills the discovered_repositories pool.

ARQ entrypoint plus a sync helper for tests + on-demand calls.
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.db.models import User
from app.db.session import session_scope
from app.services.promote_pool import promote_pool_for_user
from app.services.repo_discovery import discover_for_user
from app.utils.logging import get_logger

_log = get_logger(__name__)


async def discover_repos(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.pipeline.queue import offload

    return await offload(discover_repos_sync)


def discover_repos_sync() -> dict[str, Any]:
    db = session_scope()
    try:
        user = db.query(User).filter(User.email == settings.seed_user_email).first()
        if user is None:
            user = db.query(User).first()
        if user is None:
            _log.warning("discovery skipped: no user in DB")
            return {
                "fetched": 0, "new": 0, "updated": 0, "pool_total": 0,
                "query": "", "promoted": 0,
            }
        result = discover_for_user(db, user)
        try:
            promotion = promote_pool_for_user(db, user)
        except Exception as exc:  # pragma: no cover -- defensive
            _log.warning("promotion phase failed: %s", exc)
            promotion = {"promoted": 0, "skipped": 0, "active": 0, "cap": 0}
        result["promoted"] = promotion.get("promoted", 0)
        result["promotion_skipped"] = promotion.get("skipped", 0)
        result["active_count"] = promotion.get("active", 0)
        return result
    finally:
        db.close()
