"""Engagement poller: conservative signal classification, stale, kickoff."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.db.models import Issue, IssueComment, PipelineRun, Repository, User
from app.db.session import session_scope
from app.services import engagement_poller as ep
from app.services.issue_preflight import PreflightDecision


def _now(days_ago: int = 0) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()


def _seed(*, issue_status="commented", first_contact_days_ago=1, github_username="myname",
          nudge_days_ago: int | None = None):
    s = session_scope()
    try:
        u = s.query(User).first()
        u.github_username = github_username
        repo = Repository(
            user_id=u.id,
            upstream_url="https://github.com/demoorg/demo",
            upstream_owner="demoorg", upstream_name="demo",
            fork_url="https://github.com/myname/demo",
            fork_owner="myname", fork_name="demo",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id, github_number=7, title="bug",
            body="x", labels=["bug"], github_state="open",
            github_url="https://github.com/demoorg/demo/issues/7",
            score=80, eligibility_verdict="eligible", status=issue_status,
            reproducibility_confidence=0.85,
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        fc = IssueComment(
            issue_id=issue.id, kind="first_contact", status="posted",
            posted_text="grounded comment referencing `parser.py:parse`",
            github_comment_id=5001,
            posted_at=datetime.now(UTC) - timedelta(days=first_contact_days_ago),
        )
        s.add(fc)
        if nudge_days_ago is not None:
            s.add(IssueComment(
                issue_id=issue.id, kind="engagement_nudge", status="posted",
                posted_text="nudge", github_comment_id=5002,
                posted_at=datetime.now(UTC) - timedelta(days=nudge_days_ago),
            ))
        s.commit()
        return repo.id, issue.id
    finally:
        s.close()


class _FakeGH:
    def __init__(self, *, assignees=None, comments=None):
        self._assignees = assignees or []
        self._comments = comments or []

    def get_issue(self, full, number):
        return {"assignees": [{"login": a} for a in self._assignees]}

    def list_issue_comments(self, full, number):
        return self._comments

    def create_issue_comment(self, full, number, body):
        return {"id": 6001, "html_url": f"https://github.com/{full}/issues/{number}#c6001"}


def _run_poll(repo_id, issue_id, gh):
    """Call poll_one_issue with enqueue_run stubbed (no background threads)."""
    with patch.object(ep, "enqueue_run", return_value=999):
        s = session_scope()
        try:
            issue = s.query(Issue).filter(Issue.id == issue_id).first()
            our = ep._our_logins(s)
            return ep.poll_one_issue(s, issue, gh, our)
        finally:
            s.close()


def test_maintainer_reply_promotes_to_engaged(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9001, "body": "Good find — a fix would be welcome here.",
         "author_association": "MEMBER", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "engaged"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "engaged"
    finally:
        s.close()


def test_maintainer_decline_marks_declined(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9002, "body": "This is a duplicate of #5, closing.",
         "author_association": "OWNER", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "declined"
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "declined"
        assert i.abandon_reason == "duplicate"
    finally:
        s.close()


def test_non_maintainer_reply_is_ignored(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9003, "body": "I have the same issue!",
         "author_association": "NONE", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "waiting"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "commented"
    finally:
        s.close()


def test_assigned_to_us_promotes(tmp_env):
    repo_id, issue_id = _seed(github_username="myname")
    gh = _FakeGH(assignees=["myname"])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "engaged"


def test_assigned_to_other_declines(tmp_env):
    repo_id, issue_id = _seed(github_username="myname")
    gh = _FakeGH(assignees=["someoneelse"])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "declined"


def test_silence_past_response_window_does_not_nudge(tmp_env):
    # The 10-day response window has passed, but the 5-day grace has not.
    repo_id, issue_id = _seed(first_contact_days_ago=12)
    gh = _FakeGH(comments=[])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "waiting"
    s = session_scope()
    try:
        n = s.query(IssueComment).filter(
            IssueComment.issue_id == issue_id, IssueComment.kind == "engagement_nudge"
        ).first()
        assert n is None
    finally:
        s.close()


def test_silence_past_response_and_grace_goes_stale_without_nudge(tmp_env):
    repo_id, issue_id = _seed(first_contact_days_ago=16)
    assert _run_poll(repo_id, issue_id, _FakeGH(comments=[])) == "stale"
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).one()
        assert issue.status == "stale"
        assert issue.abandon_reason == "no_response_without_nudge"
        assert s.query(IssueComment).filter(
            IssueComment.issue_id == issue_id,
            IssueComment.kind == "engagement_nudge",
        ).count() == 0
    finally:
        s.close()


def test_maintainer_question_requires_review_without_promotion(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[{
        "id": 9010,
        "body": "Can you provide a minimal reproduction for this?",
        "author_association": "MEMBER",
        "created_at": _now(0),
    }])
    assert _run_poll(repo_id, issue_id, gh) == "waiting"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).one().status == "commented"
    finally:
        s.close()


def test_reputation_warning_declines_issue_and_pauses_repo(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[{
        "id": 9011,
        "body": "Please stop spamming our issues with low-value comments or you will be blocked.",
        "author_association": "OWNER",
        "created_at": _now(0),
    }])
    assert _run_poll(repo_id, issue_id, gh) == "declined"
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).one()
        repo = s.query(Repository).filter(Repository.id == repo_id).one()
        assert issue.abandon_reason == "reputation_warning"
        assert repo.paused is True
        assert repo.pause_reason == "maintainer_reputation_warning"
    finally:
        s.close()


def test_silence_within_window_keeps_waiting(tmp_env):
    repo_id, issue_id = _seed(first_contact_days_ago=3)
    gh = _FakeGH(comments=[])
    assert _run_poll(repo_id, issue_id, gh) == "waiting"


def test_nudged_and_still_silent_goes_stale(tmp_env):
    # nudge posted 6 days ago, default engagement_nudge_days=5
    repo_id, issue_id = _seed(first_contact_days_ago=20, nudge_days_ago=6)
    gh = _FakeGH(comments=[])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "stale"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "stale"
    finally:
        s.close()


def test_poll_engagement_sync_runs(tmp_env):
    _seed()
    gh = _FakeGH(comments=[])
    with patch.object(ep, "enqueue_run", return_value=1), patch(
        "app.services.engagement_poller.GitHubClient.for_user", return_value=gh
    ):
        counts = ep.poll_engagement_sync()
    assert counts["checked"] == 1


# --- kickoff_for_repo ------------------------------------------------------


def _seed_repo_with_detected_issues(n=4):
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
        for k in range(n):
            s.add(Issue(
                repo_id=repo.id, github_number=100 + k, title=f"bug {k}",
                body="x", labels=["bug"], github_state="open",
                github_url=f"https://github.com/o/r/issues/{100+k}",
                score=90 - k, eligibility_verdict="eligible", status="detected",
            ))
        s.commit()
        return repo.id
    finally:
        s.close()


def test_kickoff_noop_when_disabled(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", False)
    repo_id = _seed_repo_with_detected_issues()
    assert ep.kickoff_for_repo(repo_id) == 0
    s = session_scope()
    try:
        assert s.query(PipelineRun).filter(PipelineRun.kind == "engagement").count() == 0
    finally:
        s.close()


def test_kickoff_defaults_to_one_round_robin_slot(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=5)
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        queued = ep.kickoff_for_repo(repo_id)
    assert queued == 1
    assert m.call_count == 1


def test_kickoff_respects_per_repo_cap_when_batch_requested(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=5)
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 0)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        queued = ep.kickoff_for_repo(repo_id, max_to_queue=10)
    assert queued == 2
    assert m.call_count == 2


def test_kickoff_ignores_old_comments_for_outstanding_cap(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=2)
    s = session_scope()
    try:
        old_issue = Issue(
            repo_id=repo_id,
            github_number=900,
            title="old commented",
            body="x",
            labels=["bug"],
            github_state="open",
            github_url="https://github.com/o/r/issues/900",
            score=90,
            eligibility_verdict="eligible",
            status="commented",
        )
        s.add(old_issue)
        s.commit()
        s.refresh(old_issue)
        s.add(IssueComment(
            issue_id=old_issue.id,
            kind="first_contact",
            status="posted",
            posted_text="old",
            github_comment_id=9100,
            posted_at=datetime.now(UTC) - timedelta(hours=48),
        ))
        s.commit()
    finally:
        s.close()

    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 1)
    monkeypatch.setattr(cfg, "outstanding_comment_window_hours", 6)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 0)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        queued = ep.kickoff_for_repo(repo_id)
    assert queued == 1
    assert m.call_count == 1


def test_kickoff_releases_stale_running_engagement_run(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=1)
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.repo_id == repo_id).first()
        run = PipelineRun(
            repo_id=repo_id,
            issue_id=issue.id,
            kind="engagement",
            status="running",
            started_at=datetime.now(UTC) - timedelta(hours=12),
            created_at=datetime.now(UTC) - timedelta(hours=12),
        )
        s.add(run)
        s.commit()
        run_id = run.id
    finally:
        s.close()

    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 1)
    monkeypatch.setattr(cfg, "stale_engagement_run_hours", 6)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 0)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        queued = ep.kickoff_for_repo(repo_id)

    assert queued == 1
    assert m.call_count == 1
    s = session_scope()
    try:
        old_run = s.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert old_run.status == "failed"
        assert old_run.error == "stale_engagement_run_released"
        assert old_run.finished_at is not None
    finally:
        s.close()


def test_kickoff_skips_feature_candidate_and_queues_next_bug(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=0)
    s = session_scope()
    try:
        feature = Issue(
            repo_id=repo_id,
            github_number=201,
            title="Feature request: open file manager shortcut",
            body="Please add a keyboard shortcut for opening the file manager.",
            labels=["enhancement"],
            github_state="open",
            github_url="https://github.com/o/r/issues/201",
            score=99,
            eligibility_verdict="eligible",
            status="detected",
        )
        bug = Issue(
            repo_id=repo_id,
            github_number=202,
            title="CLI crashes when config is missing",
            body=(
                "Steps to reproduce: run `demo --config missing.yml`.\n"
                "Expected: a clear validation error.\n"
                "Actual: ValueError is raised before the message is printed."
            ),
            labels=[],
            github_state="open",
            github_url="https://github.com/o/r/issues/202",
            score=80,
            eligibility_verdict="eligible",
            status="detected",
        )
        s.add_all([feature, bug])
        s.commit()
        feature_id = feature.id
        bug_id = bug.id
    finally:
        s.close()

    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 0)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        queued = ep.kickoff_for_repo(repo_id)

    assert queued == 1
    assert m.call_args.kwargs["issue_id"] == bug_id
    s = session_scope()
    try:
        skipped = s.query(Issue).filter(Issue.id == feature_id).first()
        assert skipped.status == "abandoned"
        assert skipped.abandon_reason == "prefilter_feature_or_support"
    finally:
        s.close()


def test_release_orphaned_engagement_runs(tmp_env):
    repo_id = _seed_repo_with_detected_issues(n=1)
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.repo_id == repo_id).first()
        run = PipelineRun(
            repo_id=repo_id,
            issue_id=issue.id,
            kind="engagement",
            status="running",
            started_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
        )
        s.add(run)
        s.commit()
        run_id = run.id
    finally:
        s.close()

    assert ep.release_orphaned_engagement_runs_sync() == 1

    s = session_scope()
    try:
        old_run = s.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert old_run.status == "failed"
        assert old_run.error == "worker_restart_released"
        assert old_run.finished_at is not None
    finally:
        s.close()


# --- auto_kickoff_engagement sweep ---------------------------------------


def _seed_repo_with_n_issues(n: int) -> int:
    """Helper that allows multiple unique repos in the same test."""
    s = session_scope()
    try:
        u = s.query(User).first()
        existing_repos = s.query(Repository).count()
        suffix = existing_repos
        repo = Repository(
            user_id=u.id, upstream_url=f"https://github.com/o{suffix}/r",
            upstream_owner=f"o{suffix}", upstream_name="r",
            fork_url=f"https://github.com/me/r{suffix}", fork_owner="me", fork_name=f"r{suffix}",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        for k in range(n):
            s.add(Issue(
                repo_id=repo.id, github_number=100 + k, title=f"bug {k}",
                body="x", labels=["bug"], github_state="open",
                github_url=f"https://github.com/o{suffix}/r/issues/{100+k}",
                score=90 - k, eligibility_verdict="eligible", status="detected",
            ))
        s.commit()
        return repo.id
    finally:
        s.close()


def test_sweep_noop_when_disabled(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", False)
    _seed_repo_with_n_issues(3)
    out = ep.kickoff_engagement_for_all_repos_sync()
    assert out["queued"] == 0
    assert out["checked"] == 0


def test_sweep_queues_one_repo_per_cadence_window(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 12)
    _seed_repo_with_n_issues(3)
    _seed_repo_with_n_issues(3)
    _seed_repo_with_n_issues(3)
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()
    # One global queue slot is allowed per cadence window.
    assert out["queued"] == 1
    assert out["checked"] == 1
    assert out["skipped_repos"] == 2
    assert m.call_count == 1


def test_sweep_respects_global_cap_even_with_round_robin(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 5)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 4)
    _seed_repo_with_n_issues(5)
    _seed_repo_with_n_issues(5)
    _seed_repo_with_n_issues(5)
    with patch.object(ep, "enqueue_run", return_value=1), patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()
    # Global cap still applies, but round-robin only fills one slot per sweep.
    assert out["queued"] == 1


def test_sweep_skips_paused_repos(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 12)
    repo_a = _seed_repo_with_n_issues(3)
    repo_b = _seed_repo_with_n_issues(3)
    # Pause repo_a
    s = session_scope()
    try:
        s.query(Repository).filter(Repository.id == repo_a).update({"paused": True})
        s.commit()
    finally:
        s.close()
    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()
    # Only the unpaused repo should receive the single queue slot.
    assert out["queued"] == 1
    # Confirm calls are for repo_b not repo_a
    repo_ids_seen = {call.kwargs.get("repo_id") for call in m.call_args_list}
    assert repo_a not in repo_ids_seen
    assert repo_b in repo_ids_seen


def test_sweep_round_robin_prefers_repo_without_recent_engagement(tmp_env, monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 12)

    recent_repo = _seed_repo_with_n_issues(3)
    quiet_repo = _seed_repo_with_n_issues(3)

    s = session_scope()
    try:
        issue = (
            s.query(Issue)
            .filter(Issue.repo_id == recent_repo, Issue.status == "detected")
            .first()
        )
        s.add(IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            status="posted",
            posted_text="recent",
            github_comment_id=9100,
            posted_at=datetime.now(UTC) - timedelta(minutes=20),
        ))
        s.commit()
    finally:
        s.close()

    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()

    assert out["queued"] == 1
    assert m.call_args.kwargs["repo_id"] == quiet_repo


def test_sweep_waits_when_global_cadence_active(tmp_env, monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 5)
    repo_id = _seed_repo_with_n_issues(3)

    s = session_scope()
    try:
        issue = (
            s.query(Issue)
            .filter(Issue.repo_id == repo_id, Issue.status == "detected")
            .first()
        )
        s.add(IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            status="posted",
            posted_text="recent",
            github_comment_id=9200,
            posted_at=datetime.now(UTC) - timedelta(minutes=3),
        ))
        s.commit()
    finally:
        s.close()

    with patch.object(ep, "enqueue_run", return_value=1) as m:
        out = ep.kickoff_engagement_for_all_repos_sync()

    assert out["queued"] == 0
    assert out["cadence_wait_seconds"] > 0
    assert m.call_count == 0


def test_sweep_queues_after_five_minute_cadence(tmp_env, monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 5)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    repo_id = _seed_repo_with_n_issues(3)

    s = session_scope()
    try:
        issue = (
            s.query(Issue)
            .filter(Issue.repo_id == repo_id, Issue.status == "detected")
            .first()
        )
        issue.status = "commented"
        s.add(IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            status="posted",
            posted_text="older comment",
            github_comment_id=9201,
            posted_at=datetime.now(UTC) - timedelta(minutes=6),
        ))
        s.commit()
    finally:
        s.close()

    with patch.object(ep, "enqueue_run", return_value=1) as enqueue, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()

    assert out["queued"] == 1
    assert out.get("cadence_wait_seconds", 0) == 0
    enqueue.assert_called_once()


def test_sweep_no_op_when_global_cap_already_hit(tmp_env, monkeypatch):
    """If existing commented issues already saturate the cap, sweep does nothing."""
    from datetime import UTC, datetime

    from app.config import settings as cfg
    from app.db.models import IssueComment

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 5)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 2)

    repo_id = _seed_repo_with_n_issues(5)
    # Flip 2 issues to 'commented' to saturate the global cap
    s = session_scope()
    try:
        issues = (
            s.query(Issue)
            .filter(Issue.repo_id == repo_id, Issue.status == "detected")
            .limit(2)
            .all()
        )
        for idx, i in enumerate(issues):
            i.status = "commented"
            s.add(IssueComment(
                issue_id=i.id, kind="first_contact", status="posted",
                posted_text="x", github_comment_id=9000 + idx,
                posted_at=datetime.now(UTC),
            ))
        s.commit()
    finally:
        s.close()

    with patch.object(ep, "enqueue_run", return_value=1) as m:
        out = ep.kickoff_engagement_for_all_repos_sync()
    assert out["queued"] == 0
    assert m.call_count == 0


def test_sweep_moves_past_weak_repo_to_strong_candidate(tmp_env, monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "comment_global_min_interval_minutes", 0)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 5)
    monkeypatch.setattr(cfg, "max_outstanding_comments_global", 12)

    weak_repo = _seed_repo_with_n_issues(0)
    strong_repo = _seed_repo_with_n_issues(0)

    s = session_scope()
    try:
        s.add(Issue(
            repo_id=weak_repo,
            github_number=301,
            title="Open file manager keyboard shortcut",
            body="It would be useful to have a shortcut for opening the file manager.",
            labels=["enhancement"],
            github_state="open",
            github_url="https://github.com/o0/r/issues/301",
            score=99,
            eligibility_verdict="eligible",
            status="detected",
        ))
        strong = Issue(
            repo_id=strong_repo,
            github_number=302,
            title="Upgrade fails with ValueError",
            body=(
                "Steps to reproduce: run `demo upgrade` on version 1.2.3.\n"
                "Expected: upgrade completes.\n"
                "Actual: stack trace ends with ValueError: missing migration."
            ),
            labels=[],
            github_state="open",
            github_url="https://github.com/o1/r/issues/302",
            score=80,
            eligibility_verdict="eligible",
            status="detected",
        )
        s.add(strong)
        s.commit()
        strong_issue_id = strong.id
    finally:
        s.close()

    with patch.object(ep, "enqueue_run", return_value=1) as m, patch.object(
        ep.issue_preflight, "user_logins", return_value={"me"}
    ), patch.object(ep.issue_preflight, "preflight_issue", return_value=PreflightDecision(ok=True)):
        out = ep.kickoff_engagement_for_all_repos_sync()

    assert out["queued"] == 1
    assert out["checked"] == 2
    assert m.call_args.kwargs["repo_id"] == strong_repo
    assert m.call_args.kwargs["issue_id"] == strong_issue_id
