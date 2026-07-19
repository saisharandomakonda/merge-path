"""Milestone 0 contract tests for the fail-closed GitHub write boundary."""

from __future__ import annotations

import httpx
import pytest

from app.config import settings
from app.services.github_client import GitHubClient, GitHubError
from app.services.write_controls import (
    GitHubWritesDisabledError,
    github_writes_enabled,
    require_github_write,
)


def _client(handler) -> GitHubClient:
    transport = httpx.MockTransport(handler)
    client = httpx.Client(
        base_url="https://api.github.com", transport=transport, timeout=2.0
    )
    return GitHubClient(pat="test", client=client, max_retries=0)


def test_master_switch_defaults_to_disabled() -> None:
    assert github_writes_enabled() is False
    with pytest.raises(GitHubWritesDisabledError):
        require_github_write("test")


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_github_client_rejects_every_mutating_http_method(method: str) -> None:
    called = False

    def handler(_request):
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    with pytest.raises(GitHubError) as caught:
        _client(handler)._request(method, "/repos/example/project")

    assert caught.value.code == "github_writes_disabled"
    assert called is False


def test_read_requests_continue_when_writes_are_disabled() -> None:
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"full_name": "example/project"})

    assert _client(handler).get_repo("example/project")["full_name"] == "example/project"


def test_explicit_process_switch_allows_mocked_write(monkeypatch) -> None:
    monkeypatch.setattr(settings, "github_writes_enabled", True)

    def handler(request):
        assert request.method == "POST"
        return httpx.Response(201, json={"id": 7})

    result = _client(handler).create_issue_comment("example/project", 1, "body")

    assert result["id"] == 7
