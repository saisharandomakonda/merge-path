"""Service-level tests for repo_discovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch


def _gh_item(owner: str, name: str, **over) -> dict:
    base = {
        "name": name,
        "full_name": f"{owner}/{name}",
        "html_url": f"https://github.com/{owner}/{name}",
        "owner": {"login": owner},
        "language": "Python",
        "stargazers_count": 250,
        "description": "test repo",
        # >= default min_total_open_issues (300) so the client-side filter keeps it
        "open_issues_count": 400,
        "pushed_at": "2026-05-09T12:00:00Z",
    }
    base.update(over)
    return base


def test_build_search_query_default():
    from app.schemas.discovery import DiscoveryFilters
    from app.services.repo_discovery import build_search_query

    q = build_search_query(DiscoveryFilters())
    assert "language:Python" in q
    assert "stars:100..5000" in q
    assert "good-first-issues:>=1" in q
    # `label:` is not a repository qualifier; must NOT appear
    assert "label:" not in q
    assert "is:public" in q
    assert "archived:false" in q
    # `open-issues:` is not a repository-search qualifier: GitHub matches it as
    # literal text and returns 0 results. It must NEVER appear in the query;
    # min_total_open_issues is enforced client-side in discover_for_user.
    assert "open-issues:" not in q


def test_build_search_query_never_emits_open_issues_qualifier():
    from app.schemas.discovery import DiscoveryFilters
    from app.services.repo_discovery import build_search_query

    for value in (0, 300, 500):
        q = build_search_query(DiscoveryFilters(min_total_open_issues=value))
        assert "open-issues:" not in q


def test_build_search_query_help_wanted_label():
    from app.schemas.discovery import DiscoveryFilters
    from app.services.repo_discovery import build_search_query

    q = build_search_query(DiscoveryFilters(label="help wanted"))
    assert "help-wanted-issues:>=1" in q
    assert "good-first-issues:" not in q


def test_build_search_query_multilang():
    from app.schemas.discovery import DiscoveryFilters
    from app.services.repo_discovery import build_search_query

    q = build_search_query(
        DiscoveryFilters(
            languages=["python", "go", "rust"],
            min_stars=500,
            max_stars=10000,
            label=None,
            min_open_issues=0,
        )
    )
    assert "language:Python" in q
    assert "language:Go" in q
    assert "language:Rust" in q
    assert "stars:500..10000" in q
    assert "label:" not in q
    assert "good-first-issues:" not in q


def test_filters_persist_round_trip(db):
    from app.schemas.discovery import DiscoveryFilters
    from app.services.repo_discovery import get_filters, save_filters

    save_filters(db, DiscoveryFilters(languages=["go"], min_stars=200, max_stars=1000, active_cap=10))
    loaded = get_filters(db)
    assert loaded.languages == ["go"]
    assert loaded.min_stars == 200
    assert loaded.max_stars == 1000
    assert loaded.active_cap == 10


def test_discover_inserts_dedups_and_skips_existing(db, tmp_env):
    from app.db.models import DiscoveredRepository, Repository, User
    from app.services.repo_discovery import discover_for_user

    user = db.query(User).first()
    assert user is not None

    # Pre-existing real repo — must be skipped by discovery
    db.add(
        Repository(
            user_id=user.id,
            upstream_url="https://github.com/already/added",
            upstream_owner="already",
            upstream_name="added",
            fork_url="https://github.com/me/added",
            fork_owner="me",
            fork_name="added",
        )
    )
    db.commit()

    items = [
        _gh_item("alpha", "one"),
        _gh_item("beta", "two", stargazers_count=900),
        _gh_item("already", "added"),  # should be skipped
    ]

    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 3, "items": items},
    ):
        result = discover_for_user(db, user)

    assert result["fetched"] == 3
    assert result["new"] == 2
    assert result["updated"] == 0
    assert result["pool_total"] == 2

    pool = db.query(DiscoveredRepository).filter(DiscoveredRepository.user_id == user.id).all()
    pool_keys = {(r.upstream_owner, r.upstream_name) for r in pool}
    assert pool_keys == {("alpha", "one"), ("beta", "two")}

    # Second run — same items return; existing pool entries get updated
    new_items = [
        _gh_item("alpha", "one", stargazers_count=300),
        _gh_item("beta", "two", stargazers_count=950),
    ]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 2, "items": new_items},
    ):
        result2 = discover_for_user(db, user)

    assert result2["new"] == 0
    assert result2["updated"] == 2
    alpha = (
        db.query(DiscoveredRepository)
        .filter(
            DiscoveredRepository.upstream_owner == "alpha",
            DiscoveredRepository.upstream_name == "one",
        )
        .first()
    )
    assert alpha is not None
    assert alpha.stars == 300


def test_discover_filters_low_open_issue_repos_client_side(db, tmp_env):
    """min_total_open_issues is enforced on open_issues_count, not in the query."""
    from app.db.models import DiscoveredRepository, User
    from app.services.repo_discovery import discover_for_user

    user = db.query(User).first()
    items = [
        _gh_item("big", "pool", open_issues_count=350),
        _gh_item("tiny", "pool", open_issues_count=12),  # below default 300
    ]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 2, "items": items},
    ):
        result = discover_for_user(db, user)

    assert result["new"] == 1
    kept = db.query(DiscoveredRepository).filter(DiscoveredRepository.user_id == user.id).all()
    assert {(r.upstream_owner, r.upstream_name) for r in kept} == {("big", "pool")}


def test_discover_parses_pushed_at(db, tmp_env):
    from app.db.models import DiscoveredRepository, User
    from app.services.repo_discovery import discover_for_user

    user = db.query(User).first()
    items = [_gh_item("a", "b", pushed_at="2026-04-01T08:30:00Z")]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 1, "items": items},
    ):
        discover_for_user(db, user)

    row = db.query(DiscoveredRepository).first()
    assert row is not None
    assert row.pushed_at is not None
    # SQLite drops tzinfo on round-trip; compare naive UTC equivalents.
    expected = datetime(2026, 4, 1, 8, 30, tzinfo=timezone.utc)
    actual = row.pushed_at if row.pushed_at.tzinfo else row.pushed_at.replace(tzinfo=timezone.utc)
    assert abs(expected - actual) < timedelta(seconds=1)


def test_discovery_walks_pages_so_the_pool_restocks(db, tmp_env):
    """Always reading page 1 meant the shelf could never be refilled."""
    from app.db.models import User
    from app.services.repo_discovery import discover_for_user

    user = db.query(User).first()
    seen_pages = []

    def _search(_self, _query, *, sort="updated", per_page=50, page=1):
        seen_pages.append(page)
        return {"total_count": 0, "items": []}

    with patch("app.services.repo_discovery.GitHubClient.search_repositories", _search):
        for _ in range(3):
            discover_for_user(db, user)

    assert seen_pages == [1, 2, 3]
