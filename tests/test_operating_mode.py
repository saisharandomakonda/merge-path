"""Operating mode gates and settings round-trip."""

from __future__ import annotations

import pytest

from app.db.models import Issue, PipelineRun, Repository, User
from app.db.session import session_scope
from app.services.mode import (
    ALLOWED_MODES,
    ModeGateError,
    assert_kind_allowed,
    current_operating_mode,
    set_operating_mode,
)


def test_default_mode_is_commenting(tmp_env):
    assert current_operating_mode() == "commenting"


def test_set_and_read_mode(tmp_env):
    set_operating_mode("dev")
    assert current_operating_mode() == "dev"
    set_operating_mode("commenting")
    assert current_operating_mode() == "commenting"


def test_invalid_mode_rejected(tmp_env):
    with pytest.raises(ValueError):
        set_operating_mode("yolo")


def test_assert_blocks_issue_fix_in_commenting(tmp_env):
    set_operating_mode("commenting")
    with pytest.raises(ModeGateError):
        assert_kind_allowed("issue_fix")
    with pytest.raises(ModeGateError):
        assert_kind_allowed("no_brainer_fix")


def test_assert_allows_engagement_in_commenting(tmp_env):
    set_operating_mode("commenting")
    assert_kind_allowed("engagement")
    assert_kind_allowed("onboarding")
    assert_kind_allowed("rescan")


def test_assert_allows_all_in_dev(tmp_env):
    set_operating_mode("dev")
    assert_kind_allowed("issue_fix")
    assert_kind_allowed("no_brainer_fix")


# --- endpoint-level gate ---


def _seed_issue(status="engaged"):
    s = session_scope()
    try:
        u = s.query(User).first()
        repo = Repository(
            user_id=u.id, upstream_url="https://github.com/o/r",
            upstream_owner="o", upstream_name="r",
            fork_url="https://github.com/me/r", fork_owner="me", fork_name="r",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id, github_number=1, title="t", body="x",
            labels=["bug"], github_state="open",
            github_url="https://github.com/o/r/issues/1",
            score=80, eligibility_verdict="eligible", status=status,
            reproducibility_confidence=0.85,
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        return repo.id, issue.id
    finally:
        s.close()


def test_retry_allowed_in_commenting_mode_for_local_contribution(client):
    _, issue_id = _seed_issue("engaged")
    set_operating_mode("commenting")
    r = client.post(f"/api/v1/issues/{issue_id}/retry")
    assert r.status_code == 202
    assert r.json()["kind"] == "contribution"


def test_retry_allowed_in_dev_mode(client):
    _, issue_id = _seed_issue("engaged")
    set_operating_mode("dev")
    r = client.post(f"/api/v1/issues/{issue_id}/retry")
    assert r.status_code == 202


def test_fast_track_allowed_in_commenting_for_local_contribution(client):
    _, issue_id = _seed_issue("detected")
    set_operating_mode("commenting")
    r = client.post(f"/api/v1/issues/{issue_id}/fast-track")
    assert r.status_code == 202
    assert r.json()["kind"] == "contribution"
    # The safe local proposal route never changes lifecycle status directly.
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "detected"
    finally:
        s.close()


def test_settings_endpoint_round_trip(client):
    r = client.get("/api/v1/settings")
    assert r.status_code == 200
    assert r.json()["operating_mode"] in ALLOWED_MODES

    r2 = client.put("/api/v1/settings", json={"operating_mode": "dev"})
    assert r2.status_code == 200
    assert r2.json()["operating_mode"] == "dev"

    r3 = client.put("/api/v1/settings", json={"operating_mode": "nope"})
    assert r3.status_code == 422


# --- poller promotion respects mode ---


def test_promote_in_commenting_marks_engaged_but_no_fix_queued(tmp_env):
    from app.services import engagement_poller as ep

    _, issue_id = _seed_issue("commented")
    set_operating_mode("commenting")

    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        ep._promote_engaged(s, issue, reason="test")
    finally:
        s.close()

    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "engaged"
        runs = s.query(PipelineRun).filter(
            PipelineRun.issue_id == issue_id, PipelineRun.kind == "issue_fix"
        ).count()
        assert runs == 0, "fix should not be queued in commenting mode"
    finally:
        s.close()
