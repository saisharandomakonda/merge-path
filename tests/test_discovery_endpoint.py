"""API tests for /discovery/* endpoints."""

from __future__ import annotations

from unittest.mock import patch


def _gh_item(owner: str, name: str, stars: int = 200) -> dict:
    return {
        "name": name,
        "full_name": f"{owner}/{name}",
        "html_url": f"https://github.com/{owner}/{name}",
        "owner": {"login": owner},
        "language": "Python",
        "stargazers_count": stars,
        "description": "x",
        "open_issues_count": 400,
        "pushed_at": "2026-05-09T12:00:00Z",
    }


def test_get_filters_returns_defaults(client):
    r = client.get("/api/v1/discovery/filters")
    assert r.status_code == 200
    body = r.json()
    assert body["languages"] == ["python"]
    assert body["min_stars"] == 100
    assert body["max_stars"] == 5000
    assert body["active_cap"] == 50


def test_put_filters_updates_partial(client):
    r = client.put(
        "/api/v1/discovery/filters",
        json={"languages": ["go", "rust"], "active_cap": 20},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["languages"] == ["go", "rust"]
    assert body["active_cap"] == 20
    # Untouched defaults preserved
    assert body["min_stars"] == 100

    # Re-read; should persist
    r2 = client.get("/api/v1/discovery/filters")
    assert r2.json()["active_cap"] == 20


def test_put_filters_rejects_inverted_stars(client):
    r = client.put("/api/v1/discovery/filters", json={"min_stars": 5000, "max_stars": 100})
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "validation_failed"


def test_refresh_writes_to_pool(client):
    items = [_gh_item("alpha", "one", stars=150), _gh_item("beta", "two", stars=900)]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 2, "items": items},
    ):
        r = client.post("/api/v1/discovery/refresh?promote=false")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fetched"] == 2
    assert body["new"] == 2
    assert body["pool_total"] == 2


def test_pool_lists_and_sorts(client):
    items = [_gh_item("alpha", "one", stars=150), _gh_item("beta", "two", stars=900)]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 2, "items": items},
    ):
        client.post("/api/v1/discovery/refresh?promote=false")

    r = client.get("/api/v1/discovery/pool?sort=stars&direction=desc")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert body["items"][0]["upstream_owner"] == "beta"
    assert body["items"][1]["upstream_owner"] == "alpha"


def test_skip_pool_entry(client):
    items = [_gh_item("alpha", "one")]
    with patch(
        "app.services.repo_discovery.GitHubClient.search_repositories",
        return_value={"total_count": 1, "items": items},
    ):
        client.post("/api/v1/discovery/refresh?promote=false")

    pool = client.get("/api/v1/discovery/pool").json()["items"]
    assert pool, "expected at least one pool entry"
    discovered_id = pool[0]["id"]

    r = client.post(f"/api/v1/discovery/pool/{discovered_id}/skip")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "skipped"

    # Default pool view (status=pool) should now be empty
    pool_after = client.get("/api/v1/discovery/pool").json()
    assert pool_after["total"] == 0

    skipped = client.get("/api/v1/discovery/pool?status=skipped").json()
    assert skipped["total"] == 1
