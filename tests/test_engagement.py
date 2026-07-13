"""Engagement pipeline + first-contact comment tests."""

from __future__ import annotations

from unittest.mock import patch

from app.services.comment_planner import (
    _build_first_contact_prompt,
    _select_first_contact_style,
    validate_first_contact,
)
from app.services.issue_preflight import PreflightDecision

_GOOD = (
    "Reproduced this on `main` with `pytest tests/test_parser.py::test_empty`. The "
    "exception comes from `parser.py:tokenize` not guarding the empty-input case.\n\n"
    "Two ways to fix: (1) early-return an empty token list in `tokenize`, or (2) "
    "guard at the call site in `compiler.py:compile`. (1) keeps the contract in one place.\n\n"
    "Happy to open a small PR with (1) plus a regression test if that's the direction "
    "you'd want — or if it is intentionally strict here, good to know first.\n"
)


def test_first_contact_validate_pass():
    ok, reason = validate_first_contact(_GOOD)
    assert ok, reason


def test_first_contact_rejects_claiming_the_issue():
    text = _GOOD + "\nCan I work on this? Please assign it to me."
    ok, reason = validate_first_contact(text)
    assert not ok and reason.startswith("banned")


def test_first_contact_allows_grounded_comment_without_file_ref():
    text = (
        "Reproduced this locally. The bug is somewhere in the parser. Two ways to fix it, "
        "happy to open a PR with either if that direction works for you."
    )
    ok, reason = validate_first_contact(text)
    assert ok, reason


def test_first_contact_rejects_generic_comment():
    text = "I can help with this if needed. Let me know what you prefer."
    ok, reason = validate_first_contact(text)
    assert not ok and reason == "no_grounding"


def test_first_contact_rejects_too_short():
    ok, reason = validate_first_contact("Bug in `parser.py:tokenize`.")
    assert not ok and reason == "too_short"


def test_first_contact_rejects_hype():
    text = _GOOD + "\nThis is amazing, super excited to help, I'll have it by tomorrow!"
    ok, reason = validate_first_contact(text)
    assert not ok and reason.startswith("banned")


def test_first_contact_allows_eta_letters_inside_details():
    text = (
        "The reproduction details point to `parser.py:tokenize`, where the empty-input path "
        "reads the first token before checking the list. A focused fix would add the guard "
        "there with one regression test."
    )
    ok, reason = validate_first_contact(text)
    assert ok, reason


def test_first_contact_rejects_standalone_eta():
    text = (
        "The failure points to `parser.py:tokenize`, and a guard plus regression test should "
        "cover it. I can provide an ETA after maintainers confirm the direction."
    )
    ok, reason = validate_first_contact(text)
    assert not ok and reason == "banned:ETA"


def test_first_contact_prompt_selects_non_repro_style_for_weak_evidence():
    from app.db.models import Issue, IssueInvestigation

    issue = Issue(
        id=501,
        github_number=42,
        title="parser loses blank input",
        body="Blank input returns a confusing error instead of a useful message.",
        reproduction_log="engageability: source=llm engage=True confidence=0.82",
        repro_checks={"source": "llm", "file_hint": None},
    )
    investigation = IssueInvestigation(
        issue_id=501,
        structured={
            "evidence": {"strength_score": 0.2, "candidate_files": [], "file_refs": []},
            "comments": {"total_comments": 0},
        },
        markdown_summary="# Issue Investigation\n\nDecision: comment\n",
    )

    assert _select_first_contact_style(issue, investigation) == "one_gap_question"
    prompt = _build_first_contact_prompt(issue, investigation)
    assert "Comment style to use: one_gap_question" in prompt
    assert "Do not add a second question." in prompt


# --- run_first_contact -----------------------------------------------------


def _seed_repo_and_issue(confidence: float = 0.85, status: str = "detected"):
    from app.db.models import Issue, Repository, User
    from app.db.session import session_scope

    s = session_scope()
    try:
        u = s.query(User).first()
        repo = Repository(
            user_id=u.id,
            upstream_url="https://github.com/demoorg/demo",
            upstream_owner="demoorg",
            upstream_name="demo",
            fork_url="https://github.com/myname/demo",
            fork_owner="myname",
            fork_name="demo",
            health_score=80,
            health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id,
            github_number=101,
            title="tokenize crashes on empty input",
            body="When I call tokenize('') it raises IndexError.",
            labels=["bug"],
            github_state="open",
            github_url="https://github.com/demoorg/demo/issues/101",
            score=80,
            eligibility_verdict="eligible",
            status=status,
            reproducibility_confidence=confidence,
            reproduction_log="ran tokenize('') -> IndexError: list index out of range",
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        return repo.id, issue.id
    finally:
        s.close()


def _seed_comment_decision(issue_id: int) -> None:
    from app.db.models import IssueInvestigation
    from app.db.session import session_scope

    s = session_scope()
    try:
        s.add(
            IssueInvestigation(
                issue_id=issue_id,
                run_id=None,
                decision="comment",
                decision_reason="enough_evidence_for_first_contact",
                confidence=0.85,
                structured={"decision": {"value": "comment"}},
                markdown_summary="# Issue Investigation\n\nDecision: comment\n",
            )
        )
        s.commit()
    finally:
        s.close()


def _gh_comment(self, full, number, body):
    return {"id": 99001, "html_url": f"https://github.com/{full}/issues/{number}#issuecomment-99001"}


def _gh_forbidden(self, full, number, body):
    from app.services.github_client import GitHubError

    raise GitHubError("forbidden", "GitHub forbidden", status=403)


def _chat_returns_good(**kwargs):
    return _GOOD


def test_run_first_contact_posts_comment(tmp_env):
    from app.db.models import IssueComment
    from app.db.session import session_scope
    from app.services import comment_planner

    repo_id, issue_id = _seed_repo_and_issue()
    _seed_comment_decision(issue_id)
    with patch("app.services.openai_client.chat", _chat_returns_good), patch(
        "app.services.github_client.GitHubClient.create_issue_comment", _gh_comment
    ):
        posted = comment_planner.run_first_contact(repo_id, issue_id, run_id=1)
    assert posted is True

    s = session_scope()
    try:
        c = s.query(IssueComment).filter(IssueComment.issue_id == issue_id).first()
        assert c is not None
        assert c.kind == "first_contact"
        assert c.status == "posted"
        assert c.posted_text
        assert "`parser.py:tokenize`" in c.posted_text
        assert c.posted_at is not None
    finally:
        s.close()


def test_run_first_contact_retry_uses_validation_feedback(tmp_env):
    from app.services import comment_planner

    repo_id, issue_id = _seed_repo_and_issue()
    _seed_comment_decision(issue_id)
    prompts: list[str] = []

    def chat_with_grounded_retry(**kwargs):
        prompts.append(kwargs["user"])
        if len(prompts) == 1:
            return (
                "This behavior needs closer review before a focused change can be proposed "
                "with a useful regression test for the affected path."
            )
        return _GOOD

    with patch("app.services.openai_client.chat", chat_with_grounded_retry), patch(
        "app.services.github_client.GitHubClient.create_issue_comment", _gh_comment
    ), patch("app.services.comment_planner.emit_log"):
        posted = comment_planner.run_first_contact(repo_id, issue_id, run_id=1)

    assert posted is True
    assert len(prompts) == 2
    assert "failed validation with `no_grounding`" in prompts[1]


def test_run_first_contact_skips_low_confidence(tmp_env):
    from app.db.models import IssueComment
    from app.db.session import session_scope
    from app.services import comment_planner

    repo_id, issue_id = _seed_repo_and_issue(confidence=0.4)
    posted = comment_planner.run_first_contact(repo_id, issue_id, run_id=1)
    assert posted is False
    s = session_scope()
    try:
        assert s.query(IssueComment).filter(IssueComment.issue_id == issue_id).count() == 0
    finally:
        s.close()


def test_run_first_contact_idempotent(tmp_env):
    from app.db.models import IssueComment
    from app.db.session import session_scope
    from app.services import comment_planner

    repo_id, issue_id = _seed_repo_and_issue()
    _seed_comment_decision(issue_id)
    s = session_scope()
    try:
        s.add(IssueComment(issue_id=issue_id, kind="first_contact", status="posted", posted_text="x"))
        s.commit()
    finally:
        s.close()
    posted = comment_planner.run_first_contact(repo_id, issue_id, run_id=1)
    assert posted is False


def test_run_first_contact_pauses_repo_when_github_forbids_comment(tmp_env):
    from app.db.models import IssueComment, Repository
    from app.db.session import session_scope
    from app.services import comment_planner

    repo_id, issue_id = _seed_repo_and_issue()
    _seed_comment_decision(issue_id)
    with patch("app.services.openai_client.chat", _chat_returns_good), patch(
        "app.services.github_client.GitHubClient.create_issue_comment", _gh_forbidden
    ):
        posted = comment_planner.run_first_contact(repo_id, issue_id, run_id=1)

    assert posted is False
    s = session_scope()
    try:
        repo = s.query(Repository).filter(Repository.id == repo_id).first()
        assert repo.paused is True
        assert repo.pause_reason == "github_comment_forbidden"
        c = s.query(IssueComment).filter(IssueComment.issue_id == issue_id).first()
        assert c is not None
        assert c.status == "skipped"
        assert c.posted_url is None
    finally:
        s.close()


# --- full engagement pipeline ---------------------------------------------


def test_engagement_pipeline_end_to_end(tmp_env):
    from app.db.models import Issue, IssueComment, PipelineRun
    from app.db.session import session_scope
    from app.pipeline.orchestrator import run_pipeline_sync

    repo_id, issue_id = _seed_repo_and_issue()
    _seed_comment_decision(issue_id)
    s = session_scope()
    try:
        run = PipelineRun(repo_id=repo_id, issue_id=issue_id, kind="engagement", status="pending")
        s.add(run)
        s.commit()
        s.refresh(run)
        run_id = run.id
    finally:
        s.close()

    with patch(
        "app.services.issue_preflight.preflight_issue",
        return_value=PreflightDecision(ok=True),
    ), patch(
        "app.services.issue_preflight.user_logins", return_value={"me"}
    ), patch("app.services.repro_engine.run", return_value=True), patch(
        "app.services.issue_investigation.build", return_value=True
    ), patch(
        "app.services.openai_client.chat", _chat_returns_good
    ), patch("app.services.github_client.GitHubClient.create_issue_comment", _gh_comment):
        run_pipeline_sync(run_id)

    s = session_scope()
    try:
        run = s.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert run.status == "succeeded", f"status={run.status} stage={run.stage} abandon={run.abandon_reason} err={run.error}"
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        assert issue.status == "commented"
        c = s.query(IssueComment).filter(IssueComment.issue_id == issue_id, IssueComment.kind == "first_contact").first()
        assert c is not None and c.status == "posted"
    finally:
        s.close()


def test_engagement_pipeline_abandons_on_low_repro(tmp_env):
    from app.db.models import Issue, PipelineRun
    from app.db.session import session_scope
    from app.pipeline.orchestrator import run_pipeline_sync

    repo_id, issue_id = _seed_repo_and_issue(confidence=0.3)
    s = session_scope()
    try:
        run = PipelineRun(repo_id=repo_id, issue_id=issue_id, kind="engagement", status="pending")
        s.add(run)
        s.commit()
        s.refresh(run)
        run_id = run.id
    finally:
        s.close()

    with patch(
        "app.services.issue_preflight.preflight_issue",
        return_value=PreflightDecision(ok=True),
    ), patch(
        "app.services.issue_preflight.user_logins", return_value={"me"}
    ), patch("app.services.repro_engine.run", return_value=False):
        run_pipeline_sync(run_id)

    s = session_scope()
    try:
        run = s.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert run.status == "abandoned"
        assert run.abandon_reason == "repro_confidence_below_threshold"
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        assert issue.status == "detected"  # unchanged
    finally:
        s.close()
