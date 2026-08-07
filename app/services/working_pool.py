"""The working pool rotates: exhausted repos rest, fresh repos take the slot.

Promotion alone could only grow the pool, so a repository whose eligible
issues were all consumed kept its slot forever and produced nothing. Rotation
closes the loop the architecture always described — retire, revive, refill,
restock — and is the structural fix for the system running dry.

Retirement never abandons obligations: paused repositories are still swept by
the outcome observer, so replies and reviews on work we already published keep
arriving.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import DiscoveredRepository, PipelineRun, PullRequest, Repository, User
from app.pipeline.queue import enqueue_run
from app.utils.logging import get_logger

_log = get_logger(__name__)

EXHAUSTED_REASON = "exhausted_no_eligible_issues"
_ACTIVE_STATUSES = ("pending", "running", "paused")
_INDEX_KINDS = ("onboarding", "rescan")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _index_is_fresh(db: Session, repo_id: int, *, now: datetime) -> bool:
    """True when a rescan finished recently enough to trust an empty result."""
    run = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.repo_id == repo_id,
            PipelineRun.kind.in_(_INDEX_KINDS),
            PipelineRun.status == "succeeded",
        )
        .order_by(PipelineRun.finished_at.desc())
        .first()
    )
    if run is None:
        return False
    finished = _aware(run.finished_at or run.created_at)
    if finished is None:
        return False
    return finished >= now - timedelta(minutes=settings.pool_index_freshness_minutes)


def _has_active_run(db: Session, repo_id: int) -> bool:
    return (
        db.query(PipelineRun)
        .filter(PipelineRun.repo_id == repo_id, PipelineRun.status.in_(_ACTIVE_STATUSES))
        .first()
        is not None
    )


def _has_open_pr(db: Session, repo_id: int) -> bool:
    """We stay in a repo while one of our pull requests is still live."""
    return (
        db.query(PullRequest)
        .filter(
            PullRequest.repo_id == repo_id,
            PullRequest.opened_at.isnot(None),
            PullRequest.merged_at.is_(None),
            PullRequest.closed_at.is_(None),
        )
        .first()
        is not None
    )


def retire_exhausted_repos(db: Session, *, now: datetime | None = None) -> list[int]:
    """Free the slots of repositories with no work left in them."""
    from app.services.contribution_scheduler import _best_candidate
    from app.services.github_health import credential_ok

    # "No eligible issues" is a claim about upstream, and it can only be made
    # from a scan that actually read upstream. With a rejected credential every
    # scan comes back empty, and this loop then retires the entire pool for a
    # reason that is not true — 37 repositories in one day (2026-08-07).
    if not credential_ok(db):
        _log.warning("pool retirement skipped: cannot read GitHub to judge exhaustion")
        return []

    current = now or _utcnow()
    retired: list[int] = []
    for repo in db.query(Repository).filter(Repository.paused.is_(False)).all():
        if _has_active_run(db, repo.id):
            continue
        if not _index_is_fresh(db, repo.id, now=current):
            continue
        if _best_candidate(db, repo.id) is not None:
            continue
        if _has_open_pr(db, repo.id):
            continue
        repo.paused = True
        repo.pause_reason = EXHAUSTED_REASON
        repo.cooldown_until = current + timedelta(hours=settings.pool_exhausted_cooldown_hours)
        retired.append(repo.id)
    if retired:
        db.flush()
        _log.info("working pool retired exhausted repos: %s", retired)
    return retired


def revive_rested_repos(db: Session, *, now: datetime | None = None) -> list[int]:
    """Bring back a rested repository and re-index it immediately.

    Upstream files new issues continuously, so exhaustion is always temporary.
    """
    current = now or _utcnow()
    revived: list[int] = []
    rows = (
        db.query(Repository)
        .filter(Repository.paused.is_(True), Repository.pause_reason == EXHAUSTED_REASON)
        .all()
    )
    for repo in rows:
        cooldown = _aware(repo.cooldown_until)
        if cooldown is not None and cooldown > current:
            continue
        repo.paused = False
        repo.pause_reason = None
        repo.cooldown_until = None
        enqueue_run(db, repo_id=repo.id, kind="rescan")
        revived.append(repo.id)
    if revived:
        db.flush()
        _log.info("working pool revived rested repos: %s", revived)
    return revived


def _candidates_available(db: Session, user: User) -> int:
    return (
        db.query(DiscoveredRepository)
        .filter(
            DiscoveredRepository.user_id == user.id,
            DiscoveredRepository.status.in_(("pool", "awaiting_fork")),
        )
        .count()
    )


def _disk_percent_used(path: Path) -> float:
    usage = shutil.disk_usage(path)
    return (usage.used / usage.total) * 100 if usage.total else 0.0


# Debris left in the system temp dir by tooling we invoke. Codex writes its
# prompt scratch here; pip unpacks wheels here and, when the install timeout
# kills it mid-download, abandons the unpack directory. Multi-gigabyte ML
# wheels made that leak reach 30 GB and fill the disk on 2026-08-01, after
# which every SQLite write failed. Anything untouched for an hour is dead: no
# install runs that long (INSTALL_TIMEOUT_SECONDS is 900).
_TEMP_DEBRIS_GLOBS = ("mergepath-codex-*", "pip-*", "pip-unpack-*", "tmp-npm-*")
_TEMP_DEBRIS_MAX_AGE_SECONDS = 3600


def _sweep_temp_debris() -> dict[str, Any]:
    """Delete abandoned build/agent scratch. Always runs, threshold or not."""
    import tempfile
    import time

    cutoff = time.time() - _TEMP_DEBRIS_MAX_AGE_SECONDS
    tmp_root = Path(tempfile.gettempdir())
    removed: list[str] = []
    for pattern in _TEMP_DEBRIS_GLOBS:
        for entry in tmp_root.glob(pattern):
            try:
                if entry.stat().st_mtime >= cutoff:
                    continue
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed.append(entry.name)
            except OSError:
                continue
    if removed:
        _log.warning("temp janitor removed %d abandoned scratch entries", len(removed))
    return {"removed": len(removed)}


def prune_workspace(db: Session) -> dict[str, Any]:
    """Reclaim disk by deleting clones the system is not currently using.

    Holding one git clone per pooled repository is what filled the disk on
    2026-08-01; SQLite then failed every write and the whole API wedged.
    Clones are disposable — ``ensure_clone`` recreates them on demand — so the
    janitor drops the coldest ones under pressure. A repository with a run in
    flight is never touched: deleting its checkout mid-run kills the job.
    """
    swept = _sweep_temp_debris()

    root = settings.repos_dir
    if not root.exists():
        return {"pruned": [], "reason": "no_workspace", "temp_swept": swept["removed"]}
    used = _disk_percent_used(root)
    if used < settings.workspace_prune_threshold_percent:
        return {
            "pruned": [],
            "disk_percent": round(used, 1),
            "reason": "below_threshold",
            "temp_swept": swept["removed"],
        }

    busy = {
        row[0]
        for row in db.query(PipelineRun.repo_id).filter(
            PipelineRun.status.in_(_ACTIVE_STATUSES)
        )
    }
    entries: list[tuple[float, Path]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            repo_id = int(child.name)
        except ValueError:
            entries.append((0.0, child))  # orphan directory: drop it first
            continue
        if repo_id in busy:
            continue
        entries.append((child.stat().st_mtime, child))

    pruned: list[str] = []
    for _mtime, path in sorted(entries, key=lambda item: item[0]):
        if _disk_percent_used(root) <= settings.workspace_prune_target_percent:
            break
        shutil.rmtree(path, ignore_errors=True)
        pruned.append(path.name)
    if pruned:
        _log.warning(
            "workspace janitor pruned %d clones (disk was %.1f%%, now %.1f%%)",
            len(pruned),
            used,
            _disk_percent_used(root),
        )
    return {
        "pruned": pruned,
        "disk_percent_before": round(used, 1),
        "disk_percent_after": round(_disk_percent_used(root), 1),
        "temp_swept": swept["removed"],
    }


def rotate_working_pool(db: Session, user: User) -> dict[str, Any]:
    """One rotation: retire → revive → refill → restock the shelf."""
    from app.services.promote_pool import promote_pool_for_user
    from app.services.repo_discovery import discover_for_user

    now = _utcnow()
    retired = retire_exhausted_repos(db, now=now)
    revived = revive_rested_repos(db, now=now)
    db.commit()
    janitor = prune_workspace(db)

    promotion: dict[str, Any] = {"promoted": 0, "skipped": 0}
    discovered: dict[str, Any] = {"fetched": 0, "new": 0}
    if _candidates_available(db, user) == 0:
        try:
            discovered = discover_for_user(db, user)
        except Exception as exc:  # discovery is best-effort; rotation continues
            _log.warning("pool restock failed: %s", exc)
            discovered = {"error": type(exc).__name__}
    try:
        promotion = promote_pool_for_user(db, user)
    except Exception as exc:  # promotion retries next sweep
        _log.warning("pool refill failed: %s", exc)
        promotion = {"promoted": 0, "skipped": 0, "error": type(exc).__name__}

    result = {
        "retired": retired,
        "revived": revived,
        "promoted": promotion.get("promoted", 0),
        "discovered_new": discovered.get("new", 0),
        "active": (
            db.query(Repository)
            .filter(Repository.user_id == user.id, Repository.paused.is_(False))
            .count()
        ),
        "resting": (
            db.query(Repository)
            .filter(
                Repository.user_id == user.id,
                Repository.paused.is_(True),
                Repository.pause_reason == EXHAUSTED_REASON,
            )
            .count()
        ),
        "candidates_waiting": _candidates_available(db, user),
        "clones_pruned": len(janitor.get("pruned", [])),
        "disk_percent": janitor.get("disk_percent_after", janitor.get("disk_percent")),
    }
    if retired or revived or result["promoted"]:
        _log.info("working pool rotation: %s", result)
    return result
