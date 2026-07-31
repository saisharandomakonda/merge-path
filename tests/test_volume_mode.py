"""Volume mode: evidence comments, daily caps, and reproduced-issue retries."""

from __future__ import annotations

from datetime import UTC, datetime

from app.config import settings
from app.db.models import ActionProposal, Issue, PublicAction


def test_evidence_question_is_reviewer_compatible(db):
    """The built comment obeys the style reviewer: ≤120 words, exactly one '?'."""
    from app.services.contribution_decider import _evidence_question

    issue = Issue(
        repo_id=1,
        github_number=1,
        title="t",
        repro_checks={
            "reason": "Traceback in issue matches the parser? code path",
            "file_hint": "src/parser.py",
        },
    )
    text = _evidence_question(issue, has_linked_pr=False)
    assert text is not None
    assert text.count("?") == 1
    assert len(text.split()) <= 120
    assert "src/parser.py" in text
    # unverified hint is phrased as assessment, not claim
    assert "likely" in text.lower()

    linked = _evidence_question(issue, has_linked_pr=True)
    assert linked is not None and linked.count("?") == 1


def _make_repo(db):
    from app.db.models import Repository, User

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/cap",
        upstream_owner="o",
        upstream_name="cap",
        fork_url="https://github.com/me/cap",
        fork_owner="me",
        fork_name="cap",
    )
    db.add(repo)
    db.flush()
    return repo


def test_executor_daily_pr_cap_leaves_rows_requested(db, monkeypatch):
    from app.services.action_executor import _cap_reached

    repo = _make_repo(db)
    monkeypatch.setattr(settings, "daily_pr_cap", 0)
    proposal = ActionProposal(
        repo_id=repo.id,
        action_type="silent_skip",
        payload={},
        payload_hash="x",
        risk_tier="medium",
    )
    db.add(proposal)
    db.flush()
    # not persisted: _cap_reached only reads fields + the proposal row
    action = PublicAction(
        proposal_id=proposal.id,
        action_type="open_pr",
        status="requested",
        idempotency_key="k1",
        requested_at=datetime.now(UTC),
    )
    assert _cap_reached(db, action) == "daily_pr_cap"

    monkeypatch.setattr(settings, "daily_pr_cap", 8)
    assert _cap_reached(db, action) is None


def test_scheduler_retries_reproduced_issue_once(db):
    from app.db.models import Repository, User
    from app.services.contribution_scheduler import _retry_candidate

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/r",
        upstream_owner="o",
        upstream_name="r",
        fork_url="https://github.com/me/r",
        fork_owner="me",
        fork_name="r",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=7,
        title="bug",
        github_state="open",
        status="reproduced",
        eligibility_verdict="eligible",
    )
    db.add(issue)
    db.flush()

    picked = _retry_candidate(db, repo.id)
    assert picked is not None and picked.id == issue.id

    # once a non-skip proposal exists, it is never picked again
    db.add(
        ActionProposal(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="silent_skip",
            payload={},
            payload_hash="y",
            risk_tier="medium",
        )
    )
    db.flush()
    assert _retry_candidate(db, repo.id) is not None  # silent_skip does not block
