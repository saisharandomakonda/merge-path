"""Feedback loop: do we notice replies, reviews, and removals of our work?

Covers the three gaps found in the 2026-08-01 audit (see
docs/northstar/feedback_loop_plan.md):
  G1 the gateway must record the PR it opened, or the observer never sees it;
  G2 a notification on one of our PRs must resolve to that PR;
  G3 a comment of ours that disappears must become an observation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.db.models import ObservedEvent, PublicAction, PullRequest
from app.services.github_client import GitHubError
from app.services.reply_signals import NEGATIVE_SIGNALS
from tests.fixtures import patch_github
from tests.test_action_executor import _allowed_proposal
from tests.test_action_ledger import _repo_and_issue


@pytest.fixture(autouse=True)
def _no_real_push(monkeypatch):
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )


def test_gateway_records_the_pull_request_it_opened(db, monkeypatch):
    """G1: without the write-back the PR is invisible to every later sweep."""
    from app.services.action_executor import run_action_executor

    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    proposal = _allowed_proposal(db)
    pr = PullRequest(
        repo_id=proposal.repo_id,
        issue_id=proposal.issue_id,
        title="t",
        body="b",
        fork_branch_name="mergepath/x",
    )
    db.add(pr)
    db.flush()

    run_action_executor(db)

    db.refresh(pr)
    assert pr.upstream_pr_number == 4242
    assert pr.upstream_url == "https://github.com/demoorg/demo/pull/4242"
    assert pr.opened_at is not None
    assert pr.state == "open"


def test_notification_on_our_pr_resolves_to_that_pr(db):
    """G2: a /pulls/ subject used to match nothing and be dropped."""
    from app.services.event_ingress import _match_target

    repo, _issue = _repo_and_issue(db)
    pr = PullRequest(repo_id=repo.id, upstream_pr_number=3054, title="t")
    db.add(pr)
    db.flush()

    url = f"https://api.github.com/repos/{repo.upstream_owner}/{repo.upstream_name}/pulls/3054"
    matched = _match_target(db, url)
    assert matched is not None
    kind, row = matched
    assert kind == "pr" and row.id == pr.id

    # an unknown PR number is still untracked, not a false positive
    other = url.replace("3054", "999999")
    assert _match_target(db, other) is None


def test_deleted_comment_becomes_an_observation(db, monkeypatch):
    """G3: a maintainer removing our comment is the strongest negative signal."""
    from app.services.outcome_observer import _observe_our_comment_health
    from tests.test_action_ledger import _ledger_context

    repo, _issue, _playbook, policy, evidence, proposal = _ledger_context(db)
    action = PublicAction(
        proposal_id=proposal.id,
        action_type="ask_one_question",
        status="succeeded",
        idempotency_key="k-removed",
        policy_version_id=policy.id,
        evidence_content_hash=evidence.content_hash,
        requested_at=datetime.now(UTC),
        executed_at=datetime.now(UTC) - timedelta(hours=2),
        github_resource_id="555",
        github_url="https://github.com/o/r/issues/1#issuecomment-555",
    )
    db.add(action)
    db.flush()

    class _Gone:
        def get_issue_comment(self, _full, _cid):
            raise GitHubError("repo_not_found", "GitHub returned 404", status=404)

    result = _observe_our_comment_health(db, repo=repo, github=_Gone())
    assert result["comments_removed"] == 1
    event = (
        db.query(ObservedEvent)
        .filter(ObservedEvent.event_type == "our_comment_removed")
        .one()
    )
    assert event.subject_external_id == "our-comment-removed:555"

    # idempotent: a second sweep must not double-record it
    assert _observe_our_comment_health(db, repo=repo, github=_Gone())["comments_removed"] == 0


def test_live_comment_is_left_alone(db):
    """A comment that still exists produces no removal observation."""
    from app.services.outcome_observer import _observe_our_comment_health

    repo, _issue = _repo_and_issue(db)

    class _Live:
        def get_issue_comment(self, _full, _cid):
            return {"id": 1, "body": "still here"}

    assert _observe_our_comment_health(db, repo=repo, github=_Live())["comments_removed"] == 0
    assert db.query(ObservedEvent).filter(
        ObservedEvent.event_type == "our_comment_removed"
    ).count() == 0


def test_pulse_endpoints_expose_posts_and_responses(client):
    summary = client.get("/api/v1/pulse/summary")
    assert summary.status_code == 200
    body = summary.json()
    assert [w["key"] for w in body["windows"]] == ["1h", "5h", "24h", "7d"]
    for window in body["windows"]:
        for field in (
            "comments_posted",
            "prs_opened",
            "prs_merged",
            "replies_received",
            "mentions",
            "reviews_received",
            "negative_signals",
            "comments_removed",
            "actions_failed",
        ):
            assert isinstance(window[field], int)
    assert set(body["pool"]) == {
        "repos_active",
        "issues_indexed",
        "prs_open",
        "repos_resting",
        "candidates_waiting",
    }

    feed = client.get("/api/v1/pulse/comments?limit=5")
    assert feed.status_code == 200
    payload = feed.json()
    assert isinstance(payload["items"], list)
    assert "next_before" in payload and isinstance(payload["total"], int)


def test_one_broken_action_never_blocks_the_rest_of_the_outbox(db, monkeypatch):
    """A push failure (missing branch) fails that action, not the sweep."""
    from app.config import settings as app_settings
    from app.services.action_executor import execute_requested_actions, queue_allowed_proposals

    monkeypatch.setattr(app_settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: (_ for _ in ()).throw(RuntimeError("branch push failed")),
    )
    _allowed_proposal(db)  # open_pr proposal whose push will fail
    assert len(queue_allowed_proposals(db)) == 1

    result = execute_requested_actions(db)

    assert result["failed"], "the broken action must be recorded as failed"
    assert result["writes_disabled"] is False
    broken = db.query(PublicAction).one()
    # A local failure is usually our own workspace, so the action goes back on
    # the queue rather than to the graveyard — until the retry cap is spent.
    assert broken.status == "requested"
    assert (broken.last_error_code or "").startswith("local:")

    broken.attempt_count = app_settings.max_action_retries
    broken.status = "requested"
    db.flush()
    execute_requested_actions(db)
    assert db.query(PublicAction).one().status == "failed", "retries must be bounded"


def test_an_unpushable_branch_is_retired_not_retried(db, monkeypatch):
    """A push GitHub rejects for an oversized blob fails identically forever."""
    from app.config import settings as app_settings
    from app.services.action_executor import (
        execute_requested_actions,
        queue_allowed_proposals,
        revive_recoverable_failures,
    )
    from app.services.public_action_gateway import UNPUSHABLE_BRANCH_CODE

    monkeypatch.setattr(app_settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: (_ for _ in ()).throw(
            RuntimeError(
                "branch push failed: remote: error: File .mergepath-venv/x is 300.00 MB; "
                "this exceeds GitHub's file size limit. See https://gh.io/lfs"
            )
        ),
    )
    _allowed_proposal(db)
    assert len(queue_allowed_proposals(db)) == 1

    execute_requested_actions(db)
    action = db.query(PublicAction).one()
    assert action.status == "failed", "must not retry a structurally bad push"
    assert action.last_error_code == UNPUSHABLE_BRANCH_CODE

    # And the revival sweep must leave it alone rather than loop it forever.
    assert revive_recoverable_failures(db)["revived"] == 0


def test_window_counts_match_the_row_level_truth(db):
    """The SQL aggregation replaced a Python loop; it must count the same."""
    from datetime import UTC, datetime, timedelta

    from app.api.pulse import _window_counts
    from app.db.models import ObservedEvent, OutcomeLabel
    from tests.test_action_ledger import _repo_and_issue

    repo, issue = _repo_and_issue(db)
    now = datetime.now(UTC)
    mentioning = ObservedEvent(
        source="github", repo_id=repo.id, issue_id=issue.id, event_type="issue_comment",
        external_id="x-1", subject_external_id="e-1", payload_hash="h-1", occurred_at=now - timedelta(hours=2),
        raw_payload_redacted={"mentions_us": True},
    )
    quiet = ObservedEvent(
        source="github", repo_id=repo.id, issue_id=issue.id, event_type="issue_comment",
        external_id="x-2", subject_external_id="e-2", payload_hash="h-2", occurred_at=now - timedelta(hours=2),
        raw_payload_redacted={"mentions_us": False},
    )
    removed = ObservedEvent(
        source="github", repo_id=repo.id, issue_id=issue.id, event_type="our_comment_removed",
        external_id="x-3", subject_external_id="e-3", payload_hash="h-3", occurred_at=now - timedelta(hours=2),
        raw_payload_redacted={},
    )
    db.add_all([mentioning, quiet, removed])
    db.flush()
    db.add(OutcomeLabel(
        observed_event_id=mentioning.id, label=sorted(NEGATIVE_SIGNALS)[0],
        taxonomy_version="v1", classifier_version="v1",
    ))
    db.flush()

    counts = _window_counts(db, repo_ids=[repo.id], since=now - timedelta(hours=24))
    assert counts["replies_received"] == 2       # both issue_comment rows
    assert counts["mentions"] == 1               # only the one flagged mentions_us
    assert counts["comments_removed"] == 1
    assert counts["negative_signals"] == 1

    # Outside the window nothing is counted.
    empty = _window_counts(db, repo_ids=[repo.id], since=now - timedelta(minutes=1))
    assert empty["replies_received"] == 0
    assert empty["negative_signals"] == 0
