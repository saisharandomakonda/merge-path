"""Operational snapshots used by the worker, dashboard, and daily checks."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    DiscoveredRepository,
    Issue,
    IssueComment,
    PipelineRun,
    Repository,
    SettingKV,
)
from app.db.session import session_scope
from app.services.repo_discovery import get_filters

WORKER_HEARTBEAT_KEY = "operations_worker_heartbeat"
ENGAGEMENT_SWEEP_KEY = "operations_engagement_sweep"
MAINTENANCE_KEY = "operations_pipeline_maintenance"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def _store_snapshot(db: Session, key: str, payload: dict[str, Any]) -> None:
    row = db.query(SettingKV).filter(SettingKV.key == key).first()
    if row is None:
        db.add(SettingKV(key=key, value=payload))
    else:
        row.value = payload
    db.commit()


def store_operations_snapshot(key: str, payload: dict[str, Any]) -> None:
    """Persist one JSON-safe operational snapshot."""
    db = session_scope()
    try:
        _store_snapshot(db, key, payload)
    finally:
        db.close()


def record_worker_heartbeat_sync(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"at": _utcnow().isoformat()}
    if extra:
        payload["extra"] = extra
    store_operations_snapshot(WORKER_HEARTBEAT_KEY, payload)
    return payload


async def record_worker_heartbeat(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.pipeline.queue import offload

    return await offload(record_worker_heartbeat_sync)


def record_engagement_sweep(result: dict[str, Any]) -> None:
    store_operations_snapshot(
        ENGAGEMENT_SWEEP_KEY,
        {"at": _utcnow().isoformat(), "result": result},
    )


def record_pipeline_maintenance(result: dict[str, Any]) -> None:
    store_operations_snapshot(
        MAINTENANCE_KEY,
        {"at": _utcnow().isoformat(), "result": result},
    )


def _snapshot(db: Session, key: str) -> dict[str, Any] | None:
    row = db.query(SettingKV).filter(SettingKV.key == key).first()
    return row.value if row and isinstance(row.value, dict) else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def build_operations_health(db: Session) -> dict[str, Any]:
    """Return a concise, actionable view of whether autonomous work is moving."""
    now = _utcnow()
    heartbeat = _snapshot(db, WORKER_HEARTBEAT_KEY)
    heartbeat_at = _parse_iso((heartbeat or {}).get("at"))
    heartbeat_age = int((now - heartbeat_at).total_seconds()) if heartbeat_at else None
    worker_healthy = (
        heartbeat_age is not None
        and heartbeat_age <= settings.worker_heartbeat_stale_seconds
    )

    total_repos = db.query(Repository).count()
    unpaused_repos = db.query(Repository).filter(Repository.paused.is_(False)).count()
    paused_repos = total_repos - unpaused_repos
    ready_repos = (
        db.query(Repository)
        .filter(
            Repository.paused.is_(False),
            Repository.health_verdict.in_(("alive", "weak")),
        )
        .count()
    )
    discovery_pool = (
        db.query(DiscoveredRepository)
        .filter(DiscoveredRepository.status == "pool")
        .count()
    )

    usable_candidates = (
        db.query(Issue)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(
            Issue.status == "detected",
            Issue.eligibility_verdict == "eligible",
            Repository.paused.is_(False),
        )
        .count()
    )
    paused_candidates = (
        db.query(Issue)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(
            Issue.status == "detected",
            Issue.eligibility_verdict == "eligible",
            Repository.paused.is_(True),
        )
        .count()
    )

    active_runs = (
        db.query(PipelineRun)
        .filter(PipelineRun.status.in_(("pending", "running", "paused")))
        .all()
    )
    active_by_kind = dict(Counter(run.kind for run in active_runs))
    stale_cutoff = now - timedelta(hours=settings.stale_pipeline_run_hours)
    stale_active = sum(
        1
        for run in active_runs
        if _aware(run.started_at or run.created_at) < stale_cutoff
    )

    latest_comment = (
        db.query(IssueComment)
        .filter(IssueComment.status == "posted")
        .order_by(func.coalesce(IssueComment.posted_at, IssueComment.created_at).desc())
        .first()
    )
    latest_comment_at = None
    if latest_comment is not None:
        latest_comment_at = _aware(latest_comment.posted_at or latest_comment.created_at)
    comments_24h = (
        db.query(IssueComment)
        .filter(
            IssueComment.status == "posted",
            func.coalesce(IssueComment.posted_at, IssueComment.created_at) >= now - timedelta(hours=24),
        )
        .count()
    )

    latest_run = db.query(PipelineRun).order_by(PipelineRun.id.desc()).first()
    reasons: list[str] = []
    status = "healthy"
    if not worker_healthy:
        status = "critical"
        reasons.append("Worker heartbeat is missing or stale.")
    if stale_active:
        status = "critical"
        reasons.append(f"{stale_active} pipeline run(s) are stale and need recovery.")
    if usable_candidates == 0 and not active_runs:
        if status == "healthy":
            status = "degraded"
        reasons.append("No usable eligible issue is queued; onboarding or rescanning must refill candidates.")
    if latest_comment_at is None or now - latest_comment_at > timedelta(hours=24):
        if status == "healthy":
            status = "degraded"
        reasons.append("No GitHub comment has been posted in the last 24 hours.")

    summary = {
        "healthy": "Worker and engagement flow are active.",
        "degraded": "Services are online, but autonomous output needs attention.",
        "critical": "The autonomous worker or pipeline state requires recovery.",
    }[status]
    filters = get_filters(db)

    return {
        "status": status,
        "summary": summary,
        "checked_at": now.isoformat(),
        "reasons": reasons,
        "worker": {
            "healthy": worker_healthy,
            "last_seen_at": heartbeat_at.isoformat() if heartbeat_at else None,
            "age_seconds": heartbeat_age,
        },
        "repositories": {
            "total": total_repos,
            "unpaused": unpaused_repos,
            "paused": paused_repos,
            "ready": ready_repos,
            "discovery_pool": discovery_pool,
            "target": filters.active_cap,
        },
        "pipeline": {
            "active": len(active_runs),
            "active_by_kind": active_by_kind,
            "stale_active": stale_active,
            "latest_run": None if latest_run is None else {
                "id": latest_run.id,
                "kind": latest_run.kind,
                "status": latest_run.status,
                "stage": latest_run.stage,
                "error": latest_run.error,
                "abandon_reason": latest_run.abandon_reason,
                "created_at": latest_run.created_at.isoformat() if latest_run.created_at else None,
            },
        },
        "engagement": {
            "usable_candidates": usable_candidates,
            "paused_candidates": paused_candidates,
            "comments_last_24h": comments_24h,
            "latest_comment": None if latest_comment is None else {
                "id": latest_comment.id,
                "status": latest_comment.status,
                "posted_url": latest_comment.posted_url,
                "posted_at": latest_comment_at.isoformat() if latest_comment_at else None,
            },
            "last_sweep": _snapshot(db, ENGAGEMENT_SWEEP_KEY),
        },
        "maintenance": _snapshot(db, MAINTENANCE_KEY),
    }
