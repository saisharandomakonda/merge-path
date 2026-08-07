"""GitHubClient: error mapping + retry behaviour with httpx mock."""

from __future__ import annotations

import httpx
import pytest

from app.services.github_client import GitHubClient, GitHubError


def _client_with_handler(handler) -> GitHubClient:
    transport = httpx.MockTransport(handler)
    httpx_client = httpx.Client(base_url="https://api.github.com", transport=transport, timeout=2.0)
    return GitHubClient(pat="testpat", client=httpx_client, max_retries=1)


def test_pat_invalid_on_401():
    def h(req):
        return httpx.Response(401, json={"message": "bad creds"})
    with pytest.raises(GitHubError) as ei:
        _client_with_handler(h).get_authenticated_user()
    assert ei.value.code == "pat_invalid"


def test_404_repo_not_found():
    def h(req):
        return httpx.Response(404, json={"message": "not found"})
    with pytest.raises(GitHubError) as ei:
        _client_with_handler(h).get_repo("a/b")
    assert ei.value.code == "repo_not_found"


def test_500_retried_then_raises():
    counter = {"n": 0}

    def h(req):
        counter["n"] += 1
        return httpx.Response(503, json={"message": "down"})
    with pytest.raises(GitHubError) as ei:
        _client_with_handler(h).get_repo("a/b")
    assert ei.value.code == "upstream_5xx"
    assert counter["n"] >= 2  # retried at least once


def test_get_repo_success_returns_body():
    def h(req):
        return httpx.Response(200, json={"name": "react", "fork": False})
    body = _client_with_handler(h).get_repo("facebook/react")
    assert body["name"] == "react"


def test_get_readme_decodes_base64():
    import base64
    encoded = base64.b64encode(b"# hello").decode()

    def h(req):
        return httpx.Response(200, json={"encoding": "base64", "content": encoded})
    body = _client_with_handler(h).get_readme("facebook/react")
    assert body == "# hello"


def test_an_expired_token_is_named_not_slept_on(monkeypatch):
    """GitHub downgrades an expired PAT to anonymous rather than rejecting it.

    Sleeping out the anonymous reset stalled every pipeline stage for a day.
    """
    from app.services.github_client import ANONYMOUS_HOURLY_LIMIT

    slept: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))

    def h(req):
        return httpx.Response(
            403,
            headers={
                "X-RateLimit-Limit": str(ANONYMOUS_HOURLY_LIMIT),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "9999999999",
            },
            json={"message": "API rate limit exceeded"},
        )

    with pytest.raises(GitHubError) as ei:
        _client_with_handler(h).get_repo("a/b")
    assert ei.value.code == "pat_invalid"
    assert not slept, "must not wait out an hour for a credential that will never work"


def test_a_real_rate_limit_still_waits_but_within_a_stage_budget(monkeypatch):
    """A genuine 5,000/h exhaustion is a pause, not a dead credential — but the
    nap must stay under the shortest stage timeout (30s)."""
    slept: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
    counter = {"n": 0}

    def h(req):
        counter["n"] += 1
        if counter["n"] == 1:
            return httpx.Response(
                403,
                headers={
                    "X-RateLimit-Limit": "5000",
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "9999999999",
                },
                json={"message": "rate limited"},
            )
        return httpx.Response(200, json={"ok": True})

    assert _client_with_handler(h).get_repo("a/b") == {"ok": True}
    assert slept and max(slept) <= 30


def test_credential_health_reports_a_live_token():
    def h(req):
        return httpx.Response(
            200, json={"resources": {"core": {"limit": 5000, "remaining": 4980}}}
        )

    health = _client_with_handler(h).credential_health()
    assert health["ok"] is True and health["limit"] == 5000


def test_anonymous_ceiling_with_a_dead_token_names_the_token():
    """/user returns a true 401 -> the token itself is expired or revoked."""
    def h(req):
        if req.url.path == "/user":
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json={"resources": {"core": {"limit": 60, "remaining": 55}}})

    health = _client_with_handler(h).credential_health()
    assert health["ok"] is False and health["reason"] == "token_expired"


def test_anonymous_ceiling_with_a_live_token_names_the_account():
    """The token authenticates yet the quota stays anonymous: the ACCOUNT is
    restricted, and replacing the token cannot help (we tried, 2026-08-07)."""
    def h(req):
        if req.url.path == "/user":
            return httpx.Response(200, json={"login": "someone", "id": 1})
        return httpx.Response(200, json={"resources": {"core": {"limit": 60, "remaining": 55}}})

    health = _client_with_handler(h).credential_health()
    assert health["ok"] is False and health["reason"] == "account_restricted"
