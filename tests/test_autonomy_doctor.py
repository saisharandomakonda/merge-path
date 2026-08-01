"""The hourly self-check: notice a stall, find the broken link, repair it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import ActionProposal, Issue, PublicAction, Repository, User
from app.services.autonomy_doctor import (
    REPORT_KEY,
    diagnose_and_heal,
    last_report,
    output_last_hour,
)


def _repo(db) -> Repository:
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/doc",
        upstream_owner="o",
        upstream_name="doc",
        fork_url="https://github.com/me/doc",
        fork_owner="me",
        fork_name="doc",
    )
    db.add(repo)
    db.flush()
    return repo


def test_output_counts_only_what_actually_reached_github(db, tmp_env):
    from tests.test_action_ledger import _ledger_context

    _repo_row, _issue, _pb, policy, evidence, proposal = _ledger_context(db)
    now = datetime.now(UTC)
    db.add_all(
        [
            PublicAction(
                proposal_id=proposal.id,
                action_type="ask_one_question",
                status="succeeded",
                idempotency_key="sent",
                policy_version_id=policy.id,
                evidence_content_hash=evidence.content_hash,
                requested_at=now,
                executed_at=now - timedelta(minutes=10),
            ),
            PublicAction(
                proposal_id=proposal.id,
                action_type="open_pr",
                status="requested",  # queued, not sent: must not count
                idempotency_key="queued",
                policy_version_id=policy.id,
                evidence_content_hash=evidence.content_hash,
                requested_at=now,
            ),
            PublicAction(
                proposal_id=proposal.id,
                action_type="ask_one_question",
                status="succeeded",
                idempotency_key="old",
                policy_version_id=policy.id,
                evidence_content_hash=evidence.content_hash,
                requested_at=now,
                executed_at=now - timedelta(hours=3),  # outside the window
            ),
        ]
    )
    db.flush()

    assert output_last_hour(db) == {"comments": 1, "prs": 0}


def test_stall_is_diagnosed_and_the_report_is_persisted(db, tmp_env):
    """Zero output with nothing to work on = stalled, and it says where."""
    report = diagnose_and_heal(db)

    assert report["verdict"] in ("stalled", "recovering")
    assert report["output_last_hour"] == {"comments": 0, "prs": 0}
    assert report["first_broken_link"] is not None
    names = {c["name"] for c in report["checks"]}
    # the whole ladder must be walked, outermost first
    assert {
        "disk",
        "worker_heartbeat",
        "stranded_actions",
        "outbox_queue",
        "unjudged_proposals",
        "approved_not_queued",
        "runs_started",
        "candidate_issues",
        "working_pool",
    } <= names
    assert last_report(db) == report


def test_approved_work_that_was_never_queued_gets_queued(db, tmp_env, monkeypatch):
    """The exact failure that stranded 1,524 approvals must self-heal."""
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )
    from tests.test_action_executor import _allowed_proposal

    _allowed_proposal(db)
    assert db.query(PublicAction).count() == 0

    report = diagnose_and_heal(db)

    queued_check = next(c for c in report["checks"] if c["name"] == "approved_not_queued")
    assert queued_check["ok"] is False
    assert "queued 1" in (queued_check["remediation"] or "")
    assert db.query(PublicAction).count() == 1
    assert report["verdict"] == "recovering"


def test_healthy_hour_reports_healthy_and_repairs_nothing(db, tmp_env):
    from tests.test_action_ledger import _ledger_context

    _repo_row, _issue, _pb, policy, evidence, proposal = _ledger_context(db)
    proposal.status = "executed"
    db.add(
        PublicAction(
            proposal_id=proposal.id,
            action_type="ask_one_question",
            status="succeeded",
            idempotency_key="fresh",
            policy_version_id=policy.id,
            evidence_content_hash=evidence.content_hash,
            requested_at=datetime.now(UTC),
            executed_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    )
    db.add(
        Issue(
            repo_id=_repo_row.id,
            github_number=999,
            title="more work waiting",
            github_state="open",
            status="detected",
            eligibility_verdict="eligible",
        )
    )
    db.flush()

    report = diagnose_and_heal(db)

    assert report["verdict"] == "healthy"
    assert report["output_last_hour"]["comments"] == 1


def test_doctor_never_crashes_the_cron(db, tmp_env, monkeypatch):
    """A failing check must not stop the hourly job."""
    from app.services import autonomy_doctor

    monkeypatch.setattr(
        autonomy_doctor,
        "_check_outbox",
        lambda db, dx: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    result = autonomy_doctor.run_autonomy_doctor_sync()
    assert result["verdict"] == "error"


def test_stranded_action_is_reconciled_against_github(db, tmp_env, monkeypatch):
    """A worker death mid-send must not lose the action — or double-post it."""
    from app.services.action_executor import reconcile_inflight_actions
    from tests.test_action_ledger import _ledger_context

    repo, issue, _pb, policy, evidence, proposal = _ledger_context(db)
    proposal.payload = {"issue_number": issue.github_number, "body": "hello"}
    user = db.query(User).first()
    user.github_username = "viewer"
    action = PublicAction(
        proposal_id=proposal.id,
        action_type="ask_one_question",
        status="executing",
        idempotency_key="stranded",
        policy_version_id=policy.id,
        evidence_content_hash=evidence.content_hash,
        requested_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db.add(action)
    db.flush()

    # GitHub says our comment IS already there: complete it, never resend.
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full, number, **kw: [
            {"id": 77, "user": {"login": "viewer"}, "html_url": "https://gh/c/77"}
        ],
    )
    result = reconcile_inflight_actions(db, stranded_minutes=1)

    assert result["completed"] == 1 and result["requeued"] == 0
    assert action.status == "succeeded"
    assert action.github_url == "https://gh/c/77"


def test_stranded_action_with_nothing_on_github_is_requeued(db, tmp_env, monkeypatch):
    from app.services.action_executor import reconcile_inflight_actions
    from tests.test_action_ledger import _ledger_context

    repo, issue, _pb, policy, evidence, proposal = _ledger_context(db)
    proposal.payload = {"issue_number": issue.github_number, "body": "hello"}
    user = db.query(User).first()
    user.github_username = "viewer"
    action = PublicAction(
        proposal_id=proposal.id,
        action_type="ask_one_question",
        status="uncertain",
        idempotency_key="stranded-2",
        policy_version_id=policy.id,
        evidence_content_hash=evidence.content_hash,
        requested_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db.add(action)
    db.flush()

    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full, number, **kw: [],
    )
    result = reconcile_inflight_actions(db, stranded_minutes=1)

    assert result["requeued"] == 1
    assert action.status == "requested"


def test_report_key_is_stable(db, tmp_env):
    diagnose_and_heal(db)
    from app.db.models import SettingKV

    assert db.query(SettingKV).filter(SettingKV.key == REPORT_KEY).first() is not None
