"""WP5: stated contribution rules are parsed and enforced in review."""

from __future__ import annotations

from app.db.models import Repository, User
from app.services.repo_rules import (
    parse_contributing_text,
    stated_rules_for_repo,
    sync_repo_rules,
)


class _FakeClient:
    def __init__(self, files):
        self.files = files

    def get_file(self, _full_name, path):
        return self.files.get(path)


def _repo(db, name="rules"):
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


def test_parser_detects_disclosure_requirement():
    text = "If you are using any kind of AI assistance, it must be disclosed in the pull request."
    flags = parse_contributing_text(text)
    assert flags["ai_policy"] == "disclosure_required"


def test_parser_detects_disallowed_and_claim_first():
    text = "AI-generated contributions are not accepted. Please ask to be assigned before starting."
    flags = parse_contributing_text(text)
    assert flags["ai_policy"] == "disallowed"
    assert flags["claim_first"] is True


def test_parser_detects_unwelcome_and_signoff():
    text = "We do not accept pull requests. All commits need a Signed-off-by line (DCO)."
    flags = parse_contributing_text(text)
    assert flags["prs_unwelcome"] is True
    assert flags["signoff_required"] is True


def test_sync_upserts_and_reads_back(db):
    repo = _repo(db)
    client = _FakeClient({"CONTRIBUTING.md": "PRs must include tests. AI assistance must be disclosed."})
    flags = sync_repo_rules(db, repo, client)
    assert flags["tests_required"] is True
    stored = stated_rules_for_repo(db, repo.id)
    assert stored["ai_policy"] == "disclosure_required"
    assert stored["source_path"] == "CONTRIBUTING.md"
    # second sync updates in place, no duplicate rows
    client2 = _FakeClient({"CONTRIBUTING.md": "We do not accept pull requests."})
    sync_repo_rules(db, repo, client2)
    stored2 = stated_rules_for_repo(db, repo.id)
    assert stored2["prs_unwelcome"] is True


def test_missing_contributing_defaults_open(db):
    repo = _repo(db, name="norules")
    flags = sync_repo_rules(db, repo, _FakeClient({}))
    assert flags == {
        "ai_policy": "none",
        "claim_first": False,
        "signoff_required": False,
        "tests_required": False,
        "prs_unwelcome": False,
    }
