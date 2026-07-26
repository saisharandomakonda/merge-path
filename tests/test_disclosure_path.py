"""WP4/WP5: repos that mandate AI disclosure get a disclosed body, then pass review."""

from __future__ import annotations

from app.db.models import Repository, User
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


def test_disclosure_appended_when_repo_requires_it(db):
    repo = _repo(db, "discl")
    sync_repo_rules(db, repo, _Files("Any AI assistance must be disclosed in the pull request."))
    out = apply_repo_disclosure(db, repo_id=repo.id, body="Fixes the crash.")
    assert body_has_disclosure(out)
    assert out.startswith("Fixes the crash.")


def test_disclosure_not_added_when_not_required(db):
    repo = _repo(db, "nodiscl")
    sync_repo_rules(db, repo, _Files("Please run the tests before submitting."))
    out = apply_repo_disclosure(db, repo_id=repo.id, body="Fixes the crash.")
    assert out == "Fixes the crash."
    assert not body_has_disclosure(out)


def test_disclosure_not_duplicated(db):
    repo = _repo(db, "once")
    sync_repo_rules(db, repo, _Files("AI assistance must be disclosed."))
    first = apply_repo_disclosure(db, repo_id=repo.id, body="Body.")
    second = apply_repo_disclosure(db, repo_id=repo.id, body=first)
    assert second == first
    assert second.count("AI assistance disclosure") == 1


def test_reviewer_allows_disclosed_body_and_escalates_undisclosed(db):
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

    disclosed_body = apply_repo_disclosure(db, repo_id=repo.id, body="Plain body.")
    disclosed = ReviewContext(
        db=db, proposal=_Proposal(disclosed_body), repo=repo, issue=None,
        evidence=None, policy=policy, pull_request=None,
    )
    assert _repository_policy(disclosed).verdict == "allow"
