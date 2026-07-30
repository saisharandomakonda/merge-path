"""Promote pool entries → Repository rows + kick off onboarding.

Run automatically after discovery, or invoked per-entry via the API.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import DiscoveredRepository, Repository, User
from app.pipeline.queue import enqueue_run
from app.services.github_client import GitHubClient, GitHubError
from app.services.repo_discovery import get_filters
from app.utils.logging import get_logger

_log = get_logger(__name__)


def _active_count(db: Session, user_id: int) -> int:
    return (
        db.query(Repository)
        .filter(
            Repository.user_id == user_id,
            Repository.paused.is_(False),
        )
        .count()
    )


def _ensure_github_username(db: Session, user: User, gh: GitHubClient) -> None:
    """Self-heal an empty ``github_username`` from the authenticated token.

    The PAT can be provided via the environment, in which case nothing ever
    wrote the login to the user row — and every promotion would bail out.
    """
    if (user.github_username or "").strip():
        return
    try:
        login = (gh.get_authenticated_user() or {}).get("login") or ""
    except GitHubError as exc:
        _log.warning("promote: could not resolve github username: %s", exc.code)
        return
    if login:
        user.github_username = login
        db.flush()
        _log.info("promote: resolved github username from token")


def _promote_one(
    db: Session,
    user: User,
    entry: DiscoveredRepository,
    *,
    gh: GitHubClient,
) -> Repository | None:
    """Promote a pool entry, creating the fork when it does not exist yet.

    Forking is infrastructure for the fork→upstream PR model, not a public
    social action, so it happens here rather than in the Public Action
    Gateway — but only while the environment write switch is on. GitHub
    creates forks asynchronously, so an entry whose fork is not readable yet
    stays ``awaiting_fork`` and is retried on the next sweep.
    """
    from app.services.public_action_gateway import (
        PublicActionGatewayNotReady,
        ensure_fork,
    )

    full_name = f"{entry.upstream_owner}/{entry.upstream_name}"
    username = (user.github_username or "").strip()
    if not username:
        entry.status = "awaiting_fork"
        return None
    try:
        fork = gh.get_repo(f"{username}/{entry.upstream_name}")
    except GitHubError:
        try:
            ensure_fork(gh, full_name)
        except PublicActionGatewayNotReady:
            entry.status = "awaiting_fork"
            _log.info("promote: fork missing and writes disabled for %s", full_name)
            return None
        except GitHubError as exc:
            entry.status = "awaiting_fork"
            _log.warning("promote: fork creation failed for %s: %s", full_name, exc.code)
            return None
        try:
            fork = gh.get_repo(f"{username}/{entry.upstream_name}")
        except GitHubError:
            entry.status = "awaiting_fork"  # fork still materialising; retry next sweep
            _log.info("promote: fork requested for %s, not readable yet", full_name)
            return None

    fork_full = fork.get("full_name") or ""
    fork_url = fork.get("html_url") or ""
    if "/" not in fork_full or not fork_url:
        entry.status = "awaiting_fork"
        _log.info("promote: no matching fork metadata for %s", full_name)
        return None

    parent = fork.get("parent") or {}
    if parent.get("full_name") and parent.get("full_name") != full_name:
        entry.status = "awaiting_fork"
        _log.info("promote: %s is not a fork of %s", fork_full, full_name)
        return None

    fork_owner, _, fork_name = fork_full.partition("/")
    default_branch = parent.get("default_branch") or fork.get("default_branch") or "main"

    repo = Repository(
        user_id=user.id,
        upstream_url=entry.upstream_url,
        upstream_owner=entry.upstream_owner,
        upstream_name=entry.upstream_name,
        upstream_default_branch=default_branch,
        fork_url=fork_url,
        fork_owner=fork_owner,
        fork_name=fork_name,
        language=entry.language,
        stars=entry.stars,
        current_phase="A_initial",
    )
    db.add(repo)
    db.flush()

    entry.status = "promoted"
    entry.promoted_repo_id = repo.id

    enqueue_run(db, repo_id=repo.id, kind="onboarding")
    return repo


def promote_pool_for_user(
    db: Session,
    user: User,
    *,
    gh: GitHubClient | None = None,
    cap_override: int | None = None,
    batch_size: int | None = None,
) -> dict[str, Any]:
    """Fill empty working-pool slots. Paused repositories do not use the cap."""
    filters = get_filters(db)
    cap = cap_override if cap_override is not None else filters.active_cap

    active = _active_count(db, user.id)
    if active >= cap:
        return {"promoted": 0, "skipped": 0, "active": active, "cap": cap}

    slots = cap - active
    limit = min(slots, max(1, batch_size or settings.promotion_batch_size))
    pool = (
        db.query(DiscoveredRepository)
        .filter(
            DiscoveredRepository.user_id == user.id,
            # awaiting_fork entries are retried: the fork may exist by now
            # (async creation) or can be created once writes are enabled.
            DiscoveredRepository.status.in_(("pool", "awaiting_fork")),
        )
        .order_by(DiscoveredRepository.stars.desc().nullslast())
        .limit(limit)
        .all()
    )
    if not pool:
        return {"promoted": 0, "skipped": 0, "active": active, "cap": cap}

    gh = gh or GitHubClient.for_user(user)
    _ensure_github_username(db, user, gh)
    promoted = 0
    skipped = 0

    for entry in pool:
        repo = _promote_one(db, user, entry, gh=gh)
        if repo is None:
            skipped += 1
        else:
            promoted += 1

    db.commit()
    _log.info(
        "promote: cap=%s active_before=%s promoted=%s skipped=%s",
        cap,
        active,
        promoted,
        skipped,
    )
    return {"promoted": promoted, "skipped": skipped, "active": active + promoted, "cap": cap}


def promote_one_entry(
    db: Session,
    user: User,
    discovered_id: int,
    *,
    gh: GitHubClient | None = None,
) -> Repository | None:
    """Promote a single pool entry by id (bypasses the cap)."""
    entry = (
        db.query(DiscoveredRepository)
        .filter(
            DiscoveredRepository.id == discovered_id,
            DiscoveredRepository.user_id == user.id,
        )
        .first()
    )
    if entry is None or entry.status not in ("pool", "awaiting_fork"):
        return None

    gh = gh or GitHubClient.for_user(user)
    repo = _promote_one(db, user, entry, gh=gh)
    if repo is not None:
        db.commit()
    return repo
