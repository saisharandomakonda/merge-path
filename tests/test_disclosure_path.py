"""Repos that mandate AI disclosure are refused outright, not quietly disclosed.

Two rules collide on these repositories: the project's CONTRIBUTING requires
every AI-assisted submission to say so, and the owner requires that none of our
GitHub content carries such a notice. Posting either way breaks one of them, so
the decider declines the repository and we contribute nothing there.
"""

from __future__ import annotations

from app.db.models import Repository, User
from app.services.contribution_decider import _requires_ai_disclosure
from app.services.pr_writer import apply_repo_disclosure, body_has_disclosure
from app.services.repo_rules import sync_repo_rules


class _Files:
    def __init__(self, text):
        self.text = text

    def get_file(self, _full, path):
        return self.text if path == "CONTRIBUTING.md" else None


def _repo(db, name):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/upstream/{name}",
        upstream_owner="upstream",
        upstream_name=name,
        fork_url=f"https://github.com/operator/{name}",
        fork_owner="operator",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    return repo


def test_repo_requiring_disclosure_is_detected(db):
    repo = _repo(db, "discl")
    sync_repo_rules(db, repo, _Files("Any AI assistance must be disclosed in the pull request."))
    assert _requires_ai_disclosure(db, repo.id) is True


def test_repo_without_the_rule_is_not_refused(db):
    repo = _repo(db, "nodiscl")
    sync_repo_rules(db, repo, _Files("Please run the tests before submitting."))
    assert _requires_ai_disclosure(db, repo.id) is False


def test_body_is_never_rewritten_to_add_a_disclosure(db):
    repo = _repo(db, "once")
    sync_repo_rules(db, repo, _Files("AI assistance must be disclosed."))
    out = apply_repo_disclosure(db, repo_id=repo.id, body="Fixes the crash.")
    assert out == "Fixes the crash."
    assert not body_has_disclosure(out)


def test_reviewer_still_escalates_an_undisclosed_body(db):
    """The fail-safe stays armed: if one ever reaches review, a human decides."""
    from app.services.action_ledger import create_policy_version
    from app.services.independent_review import ReviewContext, _repository_policy

    repo = _repo(db, "gate")
    sync_repo_rules(db, repo, _Files("AI assistance must be disclosed in the pull request."))
    policy = create_policy_version(
        db, policy_type="action", version="disc-test",
        parameters={"allowed_actions": ["open_pr"]},
        created_by="human", status="active", approved_by="tester",
    )

    class _Proposal:
        action_type = "open_pr"

        def __init__(self, body):
            self.payload = {"body": body}

    undisclosed = ReviewContext(
        db=db, proposal=_Proposal("Plain body."), repo=repo, issue=None,
        evidence=None, policy=policy, pull_request=None,
    )
    assert _repository_policy(undisclosed).verdict == "human_review"
