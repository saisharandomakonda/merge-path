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

    repo_row, issue, _pb, policy, evidence, proposal = _ledger_context(db)
    now = datetime.now(UTC)

    def _action(key: str, kind: str, status: str, executed_at: datetime | None) -> PublicAction:
        # one outbox row per proposal (unique constraint), so give each its own
        sibling = ActionProposal(
            repo_id=repo_row.id,
            issue_id=issue.id,
            action_type=kind,
            evidence_bundle_id=proposal.evidence_bundle_id,
            policy_version_id=proposal.policy_version_id,
            payload={"body": key},
            payload_hash=f"hash-{key}",
            risk_tier="low",
        )
        db.add(sibling)
        db.flush()
        return PublicAction(
            proposal_id=sibling.id,
            action_type=kind,
            status=status,
            idempotency_key=key,
            policy_version_id=policy.id,
            evidence_content_hash=evidence.content_hash,
            requested_at=now,
            executed_at=executed_at,
        )

    db.add_all(
        [
            _action("sent", "ask_one_question", "succeeded", now - timedelta(minutes=10)),
            _action("queued", "open_pr", "requested", None),  # queued, not sent
            _action("old", "ask_one_question", "succeeded", now - timedelta(hours=3)),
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


def test_recoverable_failures_are_put_back_on_the_queue(db, tmp_env):
    """Approved work must not stay dead because delivery broke once."""
    from app.services.action_executor import revive_recoverable_failures
    from tests.test_action_ledger import _ledger_context

    repo, issue, _pb, policy, evidence, _proposal = _ledger_context(db)
    ids = []
    for idx, code in enumerate(("local:RuntimeError", "forbidden", "github_error:no commits")):
        proposal = ActionProposal(
            repo_id=repo.id, issue_id=issue.id, action_type="open_pr",
            evidence_bundle_id=evidence.id, policy_version_id=policy.id,
            payload={"title": "t", "body": "b"}, payload_hash=f"h{idx}",
            risk_tier="medium", status="allowed",
        )
        db.add(proposal)
        db.flush()
        action = PublicAction(
            proposal_id=proposal.id, idempotency_key=f"k{idx}", action_type="open_pr",
            status="failed", attempt_count=1, last_error_code=code,
            policy_version_id=policy.id, evidence_content_hash="e",
        )
        db.add(action)
        db.flush()
        ids.append((action.id, code))

    result = revive_recoverable_failures(db)
    db.flush()
    assert result["revived"] == 2  # the local + rate-limit ones, not the hard reject
    by_code = {code: db.get(PublicAction, aid).status for aid, code in ids}
    assert by_code["local:RuntimeError"] == "requested"
    assert by_code["forbidden"] == "requested"
    assert by_code["github_error:no commits"] == "failed"


def test_exhausted_retries_are_left_alone(db, tmp_env):
    from app.config import settings
    from app.services.action_executor import revive_recoverable_failures
    from tests.test_action_ledger import _ledger_context

    repo, issue, _pb, policy, evidence, _proposal = _ledger_context(db)
    proposal = ActionProposal(
        repo_id=repo.id, issue_id=issue.id, action_type="open_pr",
        evidence_bundle_id=evidence.id, policy_version_id=policy.id,
        payload={"title": "t", "body": "b"}, payload_hash="hx",
        risk_tier="medium", status="allowed",
    )
    db.add(proposal)
    db.flush()
    action = PublicAction(
        proposal_id=proposal.id, idempotency_key="kx", action_type="open_pr",
        status="failed", attempt_count=settings.max_action_retries,
        last_error_code="local:RuntimeError",
        policy_version_id=policy.id, evidence_content_hash="e",
    )
    db.add(action)
    db.flush()
    assert revive_recoverable_failures(db)["revived"] == 0
    assert db.get(PublicAction, action.id).status == "failed"


def test_a_dead_code_agent_is_named_not_hidden_as_empty_diffs(db, tmp_env):
    """A lapsed credential looked exactly like model reticence for a full day."""
    from app.db.models import Patch
    from app.services.autonomy_doctor import diagnose_and_heal

    repo = _repo(db)
    issue = Issue(
        repo_id=repo.id, github_number=11, title="t", github_state="open",
        github_url="https://github.com/u/r/issues/11",
    )
    db.add(issue)
    db.flush()
    for _ in range(3):
        db.add(Patch(issue_id=issue.id, error="codex_no_credits", status="guardrail_failed"))
    db.flush()

    report = diagnose_and_heal(db)
    agent = next(c for c in report["checks"] if c["name"] == "code_agent")
    assert agent["ok"] is False
    assert "out of credits" in agent["detail"]
    assert "owner action required" in (agent["remediation"] or "")


def test_a_working_code_agent_reports_ok(db, tmp_env):
    from app.db.models import Patch
    from app.services.autonomy_doctor import diagnose_and_heal

    repo = _repo(db)
    issue = Issue(
        repo_id=repo.id, github_number=12, title="t", github_state="open",
        github_url="https://github.com/u/r/issues/12",
    )
    db.add(issue)
    db.flush()
    for _ in range(3):
        db.add(Patch(issue_id=issue.id, status="validated"))
    db.add(Patch(issue_id=issue.id, error="empty_diff", status="guardrail_failed"))
    db.flush()

    report = diagnose_and_heal(db)
    agent = next(c for c in report["checks"] if c["name"] == "code_agent")
    assert agent["ok"] is True


def test_a_mostly_empty_sweep_still_counts_as_starved(db, tmp_env):
    """A dead agent emits the odd stray result; 100% is too strict a bar."""
    from app.db.models import Patch
    from app.services.autonomy_doctor import diagnose_and_heal

    repo = _repo(db)
    issue = Issue(
        repo_id=repo.id, github_number=13, title="t", github_state="open",
        github_url="https://github.com/u/r/issues/13",
    )
    db.add(issue)
    db.flush()
    for _ in range(9):
        db.add(Patch(issue_id=issue.id, error="empty_diff", status="guardrail_failed"))
    db.add(Patch(issue_id=issue.id, status="validated"))
    db.flush()

    report = diagnose_and_heal(db)
    agent = next(c for c in report["checks"] if c["name"] == "code_agent")
    assert agent["ok"] is False
    assert "9/10" in agent["detail"]


def test_unrevivable_failures_do_not_raise_a_permanent_false_alarm(db, tmp_env):
    """Counting failures we can never retry named this the first broken link
    every hour, with nothing to repair — noise that hides a real fault."""
    from app.services.action_executor import count_recoverable_failures
    from app.services.autonomy_doctor import diagnose_and_heal
    from tests.test_action_ledger import _ledger_context

    repo, issue, _pb, policy, evidence, _proposal = _ledger_context(db)
    for idx, code in enumerate(("local:unpushable_branch", "github_error:Validation Failed")):
        proposal = ActionProposal(
            repo_id=repo.id, issue_id=issue.id, action_type="open_pr",
            evidence_bundle_id=evidence.id, policy_version_id=policy.id,
            payload={"title": "t", "body": "b"}, payload_hash=f"pf{idx}",
            risk_tier="medium", status="allowed",
        )
        db.add(proposal)
        db.flush()
        db.add(PublicAction(
            proposal_id=proposal.id, idempotency_key=f"pf{idx}", action_type="open_pr",
            status="failed", attempt_count=1, last_error_code=code,
            policy_version_id=policy.id, evidence_content_hash="e",
        ))
    db.flush()

    assert count_recoverable_failures(db) == 0
    report = diagnose_and_heal(db)
    check = next(c for c in report["checks"] if c["name"] == "recoverable_failures")
    assert check["ok"] is True
    assert check["remediation"] is None


def test_stale_deployment_is_reported(db, tmp_env, monkeypatch):
    """Code pushed but never pulled looks exactly like a fix that did not work."""
    from app.services import autonomy_doctor

    calls = {}

    def _fake_run(cmd, **kwargs):
        from types import SimpleNamespace

        args = tuple(cmd[1:])
        calls[args] = calls.get(args, 0) + 1
        table = {
            ("rev-parse", "--abbrev-ref", "HEAD"): "main",
            ("fetch", "--quiet", "origin", "main"): "",
            ("rev-parse", "HEAD"): "aaaaaaaaaaaa",
            ("rev-parse", "origin/main"): "bbbbbbbbbbbb",
            ("rev-list", "--count", "HEAD..origin/main"): "3",
        }
        return SimpleNamespace(returncode=0, stdout=table.get(args, ""), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_run)
    check = autonomy_doctor._deployed_version_check()
    assert check.ok is False
    assert "3 commit(s) behind" in check.detail


def test_current_deployment_is_quiet(db, tmp_env, monkeypatch):
    from app.services import autonomy_doctor

    def _fake_run(cmd, **kwargs):
        from types import SimpleNamespace

        args = tuple(cmd[1:])
        table = {
            ("rev-parse", "--abbrev-ref", "HEAD"): "main",
            ("fetch", "--quiet", "origin", "main"): "",
            ("rev-parse", "HEAD"): "cccccccccccc",
            ("rev-parse", "origin/main"): "cccccccccccc",
        }
        return SimpleNamespace(returncode=0, stdout=table.get(args, ""), stderr="")

    monkeypatch.setattr("subprocess.run", _fake_run)
    check = autonomy_doctor._deployed_version_check()
    assert check.ok is True
    assert "current" in check.detail
