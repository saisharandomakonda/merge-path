"""/settings endpoints."""

from __future__ import annotations


def test_get_settings_default(client, monkeypatch):
    monkeypatch.setattr("app.services.codex_runner.CodexRunner.health_check", lambda self: True)
    r = client.get("/api/v1/settings")
    j = r.json()
    assert j["github_pat_set"] is False
    assert j["github_writes_enabled"] is False
    assert j["pause_all"] is False
    assert j["codex_healthy"] is True
    assert j["auto_engage_after_onboarding"] is True
    assert j["max_outstanding_comments_per_repo"] == 2
    assert j["max_outstanding_comments_global"] == 100
    assert j["comment_global_min_interval_minutes"] == 5
    assert j["outstanding_comment_window_hours"] == 6


def test_update_settings(client):
    r = client.put(
        "/api/v1/settings",
        json={
            "buffer_multiplier": 3.0,
            "pause_all": True,
            "auto_engage_after_onboarding": False,
            "max_outstanding_comments_per_repo": 3,
            "max_outstanding_comments_global": 120,
            "comment_global_min_interval_minutes": 20,
            "outstanding_comment_window_hours": 4,
        },
    )
    j = r.json()
    assert j["buffer_multiplier"] == 3.0
    assert j["pause_all"] is True
    assert j["auto_engage_after_onboarding"] is False
    assert j["max_outstanding_comments_per_repo"] == 3
    assert j["max_outstanding_comments_global"] == 120
    assert j["comment_global_min_interval_minutes"] == 20
    assert j["outstanding_comment_window_hours"] == 4


def test_save_pat_ok(client, monkeypatch):
    def ok(self):
        return {"login": "myname"}
    monkeypatch.setattr("app.services.github_client.GitHubClient.get_authenticated_user", ok)
    r = client.put("/api/v1/settings/pat", json={"github_pat": "ghp_test"})
    assert r.status_code == 200
    assert r.json()["github_username"] == "myname"
