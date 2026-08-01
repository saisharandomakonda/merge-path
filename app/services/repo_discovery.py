"""Auto-discover GitHub repos via the Search API.

Filters live in `settings_kv` under key DISCOVERY_FILTERS_KEY. The cron
task and the manual refresh endpoint both call `discover_for_user`.

Repositories already present (in either `repositories` or
`discovered_repositories`) are skipped; existing pool entries get their
metadata refreshed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import DiscoveredRepository, Repository, SettingKV, User
from app.schemas.discovery import DiscoveryFilters
from app.services.github_client import GitHubClient, GitHubError
from app.utils.logging import get_logger

_log = get_logger(__name__)

DISCOVERY_FILTERS_KEY = "discovery_filters"
DISCOVERY_CURSOR_KEY = "discovery_page_cursor"
# GitHub search exposes 1000 results per query; with per_page<=100 that is at
# most 10 pages. Walking them in turn is what keeps the shelf restocked once
# the first page is fully promoted.
_MAX_SEARCH_PAGES = 10


def _next_page(db: Session, *, per_page: int) -> int:
    """Advance a persistent page cursor so each sweep sees new repositories."""
    pages = max(1, min(_MAX_SEARCH_PAGES, 1000 // max(1, per_page)))
    row = db.query(SettingKV).filter(SettingKV.key == DISCOVERY_CURSOR_KEY).first()
    current = 0
    if row and isinstance(row.value, dict):
        raw = row.value.get("v")
        if isinstance(raw, int):
            current = raw
    page = (current % pages) + 1
    if row is None:
        db.add(SettingKV(key=DISCOVERY_CURSOR_KEY, value={"v": page}))
    else:
        row.value = {"v": page}
    return page


_LANGUAGE_QUERY_NAMES = {
    "python": "Python",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "go": "Go",
    "rust": "Rust",
}


def get_filters(db: Session) -> DiscoveryFilters:
    row = db.query(SettingKV).filter(SettingKV.key == DISCOVERY_FILTERS_KEY).first()
    if row and isinstance(row.value, dict):
        try:
            return DiscoveryFilters.model_validate(row.value)
        except Exception as exc:
            _log.warning("invalid discovery_filters in settings_kv: %s", exc)
    return DiscoveryFilters()


def save_filters(db: Session, filters: DiscoveryFilters) -> None:
    payload = filters.model_dump()
    row = db.query(SettingKV).filter(SettingKV.key == DISCOVERY_FILTERS_KEY).first()
    if row is None:
        row = SettingKV(key=DISCOVERY_FILTERS_KEY, value=payload)
        db.add(row)
    else:
        row.value = payload
    db.commit()


def build_search_query(filters: DiscoveryFilters) -> str:
    """Build a GitHub /search/repositories query.

    Note: `label:` is an issue/PR qualifier and does NOT work on repository
    search. We use `good-first-issues:` / `help-wanted-issues:` instead,
    which are first-class repo qualifiers.
    """
    parts: list[str] = []

    langs = [_LANGUAGE_QUERY_NAMES[lang] for lang in filters.languages if lang in _LANGUAGE_QUERY_NAMES]
    if langs:
        parts.append(" ".join(f"language:{name}" for name in langs))

    if filters.max_stars >= filters.min_stars:
        parts.append(f"stars:{filters.min_stars}..{filters.max_stars}")
    else:
        parts.append(f"stars:>={filters.min_stars}")

    label = (filters.label or "").strip().lower()
    if label in {"help wanted", "help-wanted"}:
        parts.append(f"help-wanted-issues:>={max(filters.min_open_issues, 1)}")
    elif label:
        # Default: anything else is treated as "good first issue" intent
        parts.append(f"good-first-issues:>={max(filters.min_open_issues, 1)}")
    elif filters.min_open_issues > 0:
        parts.append(f"good-first-issues:>={filters.min_open_issues}")

    # NOTE: `open-issues:` is NOT a valid repository-search qualifier — GitHub
    # treats it as literal text and returns zero results. The
    # min_total_open_issues filter is applied client-side in discover_for_user
    # using each item's `open_issues_count`.

    if filters.pushed_within_days > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=filters.pushed_within_days)).date().isoformat()
        parts.append(f"pushed:>{cutoff}")

    parts.append("is:public")
    parts.append("archived:false")

    return " ".join(parts)


def _parse_pushed_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _existing_repo_keys(db: Session, user_id: int) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for owner, name in db.query(Repository.upstream_owner, Repository.upstream_name).filter(
        Repository.user_id == user_id
    ):
        keys.add((owner.lower(), name.lower()))
    return keys


def discover_for_user(
    db: Session,
    user: User,
    *,
    client: GitHubClient | None = None,
) -> dict[str, Any]:
    filters = get_filters(db)
    query = build_search_query(filters)
    gh = client or GitHubClient.for_user(user)

    page = _next_page(db, per_page=filters.per_run_limit)
    try:
        result = gh.search_repositories(
            query, sort="updated", per_page=filters.per_run_limit, page=page
        )
    except GitHubError as exc:
        _log.error("discovery search failed: %s", exc.message)
        raise

    items = result.get("items") or []
    fetched = len(items)
    # Client-side filter for total open issues (see build_search_query note).
    min_total = getattr(filters, "min_total_open_issues", 0) or 0
    if min_total > 0:
        items = [i for i in items if (i.get("open_issues_count") or 0) >= min_total]
    skip_keys = _existing_repo_keys(db, user.id)

    new_count = 0
    updated_count = 0

    for item in items:
        owner = (item.get("owner") or {}).get("login")
        name = item.get("name")
        if not owner or not name:
            continue
        if (owner.lower(), name.lower()) in skip_keys:
            continue

        existing = (
            db.query(DiscoveredRepository)
            .filter(
                DiscoveredRepository.user_id == user.id,
                DiscoveredRepository.upstream_owner == owner,
                DiscoveredRepository.upstream_name == name,
            )
            .first()
        )

        full_name = item.get("full_name") or f"{owner}/{name}"
        upstream_url = item.get("html_url") or f"https://github.com/{full_name}"
        language = item.get("language")
        stars = item.get("stargazers_count")
        description = item.get("description")
        open_issues = item.get("open_issues_count")
        pushed_at = _parse_pushed_at(item.get("pushed_at"))

        if existing is None:
            db.add(
                DiscoveredRepository(
                    user_id=user.id,
                    upstream_owner=owner,
                    upstream_name=name,
                    upstream_url=upstream_url,
                    language=language,
                    stars=stars,
                    description=description,
                    open_issues_count=open_issues,
                    pushed_at=pushed_at,
                    status="pool",
                )
            )
            new_count += 1
        else:
            existing.upstream_url = upstream_url
            existing.language = language
            existing.stars = stars
            existing.description = description
            existing.open_issues_count = open_issues
            existing.pushed_at = pushed_at
            updated_count += 1

    db.commit()

    pool_total = (
        db.query(DiscoveredRepository)
        .filter(DiscoveredRepository.user_id == user.id, DiscoveredRepository.status == "pool")
        .count()
    )

    _log.info(
        "discovery: page=%s fetched=%s new=%s updated=%s pool_total=%s query=%s",
        page,
        fetched,
        new_count,
        updated_count,
        pool_total,
        query,
    )

    return {
        "fetched": fetched,
        "new": new_count,
        "updated": updated_count,
        "pool_total": pool_total,
        "page": page,
        "query": query,
    }
