"""Tests for the pool → active promotion service."""

from __future__ import annotations

from unittest.mock import patch


def _seed_pool(db, user_id: int, count: int) -> list:
    from app.db.models import DiscoveredRepository, User

    user = db.get(User, user_id)
    assert user is not None
    user.github_username = "viewer"
    rows = []
    for i in range(count):
        r = DiscoveredRepository(
            user_id=user_id,
            upstream_owner=f"owner{i}",
            upstream_name=f"repo{i}",
            upstream_url=f"https://github.com/owner{i}/repo{i}",
            language="Python",
            stars=1000 - i * 50,  # descending
            status="pool",
        )
        db.add(r)
        rows.append(r)
    db.commit()
    return rows


def _fork_response(full_name: str, viewer: str = "viewer") -> dict:
    owner, name = full_name.split("/", 1)
    return {
        "name": name,
        "full_name": f"{viewer}/{name}",
        "html_url": f"https://github.com/{viewer}/{name}",
        "default_branch": "main",
        "fork": True,
        "parent": {},
    }


def test_promote_fills_empty_active_slots(db, tmp_env):
    from app.db.models import DiscoveredRepository, Repository, User
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    _seed_pool(db, user.id, count=5)

    # default active_cap = 50; nothing active yet so all 5 should promote
    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    assert result["promoted"] == 5
    assert result["skipped"] == 0
    assert result["active"] == 5

    repos = db.query(Repository).filter(Repository.user_id == user.id).all()
    assert len(repos) == 5
    # promoted entries should be marked
    promoted = (
        db.query(DiscoveredRepository)
        .filter(DiscoveredRepository.status == "promoted")
        .all()
    )
    assert len(promoted) == 5
    assert all(p.promoted_repo_id is not None for p in promoted)


def test_promote_respects_cap(db, tmp_env):
    from app.db.models import Repository, User
    from app.schemas.discovery import DiscoveryFilters
    from app.services.promote_pool import promote_pool_for_user
    from app.services.repo_discovery import save_filters

    user = db.query(User).first()
    save_filters(db, DiscoveryFilters(active_cap=3))
    _seed_pool(db, user.id, count=5)

    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    assert result["promoted"] == 3
    assert result["active"] == 3
    assert db.query(Repository).filter(Repository.user_id == user.id).count() == 3


def test_promote_limits_each_batch(db, tmp_env):
    from app.db.models import Repository, User
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    _seed_pool(db, user.id, count=6)

    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user, cap_override=20, batch_size=2)

    assert result["promoted"] == 2
    assert result["active"] == 2
    assert db.query(Repository).filter(Repository.user_id == user.id).count() == 2


def test_promote_skips_when_cap_full(db, tmp_env):
    from app.db.models import Repository, User
    from app.schemas.discovery import DiscoveryFilters
    from app.services.promote_pool import promote_pool_for_user
    from app.services.repo_discovery import save_filters

    user = db.query(User).first()
    save_filters(db, DiscoveryFilters(active_cap=2))

    # Pre-fill with 2 active repos
    for i in range(2):
        db.add(
            Repository(
                user_id=user.id,
                upstream_url=f"https://github.com/x/r{i}",
                upstream_owner="x",
                upstream_name=f"r{i}",
                fork_url=f"https://github.com/me/r{i}",
                fork_owner="me",
                fork_name=f"r{i}",
            )
        )
    db.commit()
    _seed_pool(db, user.id, count=3)

    result = promote_pool_for_user(db, user)
    assert result["promoted"] == 0
    assert result["active"] == 2


def test_paused_repositories_release_working_pool_slots(db, tmp_env):
    from app.db.models import Repository, User
    from app.schemas.discovery import DiscoveryFilters
    from app.services.promote_pool import promote_pool_for_user
    from app.services.repo_discovery import save_filters

    user = db.query(User).first()
    save_filters(db, DiscoveryFilters(active_cap=3))

    for i, paused in enumerate((False, True, True)):
        db.add(
            Repository(
                user_id=user.id,
                upstream_url=f"https://github.com/existing/r{i}",
                upstream_owner="existing",
                upstream_name=f"r{i}",
                fork_url=f"https://github.com/me/r{i}",
                fork_owner="me",
                fork_name=f"r{i}",
                paused=paused,
            )
        )
    db.commit()
    _seed_pool(db, user.id, count=4)

    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    assert result["promoted"] == 2
    assert result["active"] == 3
    assert db.query(Repository).filter(Repository.paused.is_(False)).count() == 3
    assert db.query(Repository).filter(Repository.paused.is_(True)).count() == 2


def test_promote_marks_entry_awaiting_fork_when_read_fails(db, tmp_env):
    from app.db.models import DiscoveredRepository, Repository, User
    from app.services.github_client import GitHubError
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    _seed_pool(db, user.id, count=3)

    def _fork(full, **_):
        if full.endswith("/repo1"):
            raise GitHubError("forbidden", "rate limited", status=403)
        return _fork_response(full)

    with patch("app.services.promote_pool.GitHubClient.get_repo", side_effect=_fork), patch(
        "app.services.promote_pool.enqueue_run", return_value=1
    ):
        result = promote_pool_for_user(db, user)

    assert result["promoted"] == 2
    assert result["skipped"] == 1
    assert db.query(Repository).filter(Repository.user_id == user.id).count() == 2

    # The failed entry is explicit; no fork is created as a side effect.
    awaiting_fork = (
        db.query(DiscoveredRepository)
        .filter(
            DiscoveredRepository.upstream_owner == "owner1",
            DiscoveredRepository.status == "awaiting_fork",
        )
        .first()
    )
    assert awaiting_fork is not None


def test_promote_creates_fork_when_writes_enabled(db, tmp_env):
    """A missing fork is created through the client, then promoted once readable."""
    from app.db.models import Repository, User
    from app.services.github_client import GitHubError
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    _seed_pool(db, user.id, count=1)

    calls = {"get": 0}

    def _get_repo(full, **_):
        calls["get"] += 1
        if calls["get"] == 1:  # fork does not exist before creation
            raise GitHubError("not_found", "missing", status=404)
        return _fork_response(f"owner0/{full.split('/', 1)[1]}")

    with patch(
        "app.services.public_action_gateway.github_writes_enabled", return_value=True
    ), patch(
        "app.services.promote_pool.GitHubClient.get_repo", side_effect=_get_repo
    ), patch(
        "app.services.github_client.GitHubClient.fork_repo", return_value={}
    ) as fork_call, patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    fork_call.assert_called_once_with("owner0/repo0", default_branch_only=True)
    assert result["promoted"] == 1
    assert db.query(Repository).filter(Repository.user_id == user.id).count() == 1


def test_awaiting_fork_entries_are_retried(db, tmp_env):
    """awaiting_fork survives one sweep and promotes on the next when the fork appears."""
    from app.db.models import DiscoveredRepository, User
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    rows = _seed_pool(db, user.id, count=1)
    rows[0].status = "awaiting_fork"
    db.commit()

    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    assert result["promoted"] == 1
    entry = db.query(DiscoveredRepository).first()
    assert entry.status == "promoted"


def test_promote_resolves_missing_username_from_token(db, tmp_env):
    """An env-provided PAT means github_username may be unset; resolve it."""
    from app.db.models import Repository, User
    from app.services.promote_pool import promote_pool_for_user

    user = db.query(User).first()
    _seed_pool(db, user.id, count=1)
    user.github_username = None
    db.commit()

    with patch(
        "app.services.promote_pool.GitHubClient.get_authenticated_user",
        return_value={"login": "viewer"},
    ), patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        result = promote_pool_for_user(db, user)

    assert user.github_username == "viewer"
    assert result["promoted"] == 1
    assert db.query(Repository).filter(Repository.user_id == user.id).count() == 1


def test_promote_one_entry_endpoint_path(client):
    from app.db.models import DiscoveredRepository, User
    from app.db.session import session_scope

    db = session_scope()
    try:
        user = db.query(User).first()
        user.github_username = "viewer"
        e = DiscoveredRepository(
            user_id=user.id,
            upstream_owner="alpha",
            upstream_name="one",
            upstream_url="https://github.com/alpha/one",
            language="Python",
            stars=1234,
        )
        db.add(e)
        db.commit()
        db.refresh(e)
        entry_id = e.id
    finally:
        db.close()

    with patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        r = client.post(f"/api/v1/discovery/pool/{entry_id}/promote")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["upstream"] == "alpha/one"
    assert body["fork"].endswith("/one")


def test_refresh_with_promote_combined(client):
    from app.db.models import User
    from app.db.session import session_scope

    db = session_scope()
    try:
        user = db.query(User).first()
        assert user is not None
        user.github_username = "viewer"
        db.commit()
    finally:
        db.close()
    items = [
        {
            "name": f"r{i}",
            "full_name": f"o/r{i}",
            "html_url": f"https://github.com/o/r{i}",
            "owner": {"login": "o"},
            "language": "Python",
            "stargazers_count": 500 - i,
            "open_issues_count": 350,
            "pushed_at": "2026-05-01T00:00:00Z",
            "description": None,
        }
        for i in range(3)
    ]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 3, "items": items},
    ), patch(
        "app.services.promote_pool.GitHubClient.get_repo",
        side_effect=lambda full, **_: _fork_response(full),
    ), patch("app.services.promote_pool.enqueue_run", return_value=1):
        r = client.post("/api/v1/discovery/refresh")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fetched"] == 3
    assert body["new"] == 3
    assert body["promoted"] == 3
    assert body["active_count"] == 3
