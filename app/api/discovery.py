"""Discovery endpoints — filters CRUD + manual refresh + pool listing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import DiscoveredRepository, User
from app.db.session import get_db
from app.schemas.discovery import (
    DiscoveredRepoOut,
    DiscoveryFilters,
    DiscoveryFiltersUpdate,
    DiscoveryRefreshResponse,
)
from app.services.github_client import GitHubError
from app.services.promote_pool import promote_one_entry, promote_pool_for_user
from app.services.repo_discovery import discover_for_user, get_filters, save_filters

router = APIRouter()


@router.get("/discovery/filters")
def read_filters(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return get_filters(db).model_dump()


@router.put("/discovery/filters")
def update_filters(
    body: DiscoveryFiltersUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    current = get_filters(db).model_dump()
    patch = body.model_dump(exclude_none=True)
    current.update(patch)
    merged = DiscoveryFilters.model_validate(current)
    if merged.max_stars < merged.min_stars:
        raise HTTPException(
            status_code=422,
            detail={"error": "validation_failed", "message": "max_stars must be >= min_stars"},
        )
    save_filters(db, merged)
    return merged.model_dump()


@router.post("/discovery/refresh")
def refresh_now(
    promote: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    try:
        result = discover_for_user(db, user)
    except GitHubError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": exc.message},
        ) from None

    out = DiscoveryRefreshResponse(**result).model_dump()
    if promote:
        try:
            promotion = promote_pool_for_user(db, user)
        except GitHubError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={"error": exc.code, "message": exc.message},
            ) from None
        out["promoted"] = promotion["promoted"]
        out["promotion_skipped"] = promotion["skipped"]
        out["active_count"] = promotion["active"]
    return out


@router.post("/discovery/pool/{discovered_id}/promote")
def promote_pool_entry(
    discovered_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    try:
        repo = promote_one_entry(db, user, discovered_id)
    except GitHubError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": exc.message},
        ) from None
    if repo is None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "promote_failed",
                "message": "entry not in pool, or fork could not be created",
            },
        )
    return {
        "discovered_id": discovered_id,
        "repo_id": repo.id,
        "upstream": f"{repo.upstream_owner}/{repo.upstream_name}",
        "fork": f"{repo.fork_owner}/{repo.fork_name}",
    }


@router.get("/discovery/pool")
def list_pool(
    status: str | None = Query(default="pool"),
    language: str | None = None,
    sort: str = Query(default="stars", pattern="^(stars|first_seen_at|last_seen_at|pushed_at)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    q = db.query(DiscoveredRepository).filter(DiscoveredRepository.user_id == user.id)
    if status:
        q = q.filter(DiscoveredRepository.status == status)
    if language:
        q = q.filter(DiscoveredRepository.language == language)

    total = q.count()
    column = getattr(DiscoveredRepository, sort)
    q = q.order_by(column.desc() if direction == "desc" else column.asc())
    rows = q.offset((page - 1) * page_size).limit(page_size).all()

    items = [DiscoveredRepoOut.model_validate(r, from_attributes=True).model_dump() for r in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/discovery/pool/{discovered_id}/skip")
def skip_pool_entry(
    discovered_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    row = (
        db.query(DiscoveredRepository)
        .filter(DiscoveredRepository.id == discovered_id, DiscoveredRepository.user_id == user.id)
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "discovered_not_found", "message": "no such pool entry"},
        )
    row.status = "skipped"
    db.commit()
    return {"id": row.id, "status": row.status}
