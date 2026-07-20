from __future__ import annotations

from app.db.models import FixPlan, Issue, Patch
from app.services.pr_writer import _deterministic, validate_pr


def test_validate_pr_pass():
    body = "Fix empty input handling and add focused validation."
    ok, reason = validate_pr("fix: empty input crash", body, 1)
    assert ok, reason


def test_validate_pr_rejects_empty_title():
    ok, reason = validate_pr("", "A locally prepared draft.", 1)
    assert not ok and reason == "title_length"


def test_validate_pr_rejects_empty_body():
    ok, reason = validate_pr("fix: x", "", 1)
    assert not ok and reason == "empty_body"


def test_validate_pr_leaves_style_to_independent_review():
    ok, reason = validate_pr("amazing fix for crash", "Fact-backed draft.", 1)
    assert ok and reason is None


def test_deterministic_template_emits_evidence_summary_without_pr_promise():
    issue = Issue(repo_id=1, github_number=42, title="empty input crashes", body="x")
    plan = FixPlan(issue_id=1, root_cause="empty list", approach="add guard", target_files=["app/p.py"])
    patch = Patch(issue_id=1, files_modified=["app/p.py"], loc_added=3, loc_removed=0)
    title, body = _deterministic("fix(<scope>): <desc>", issue, plan, patch, "pytest")
    assert title.startswith("fix:")
    assert "Evidence:" in body
    assert "Fixes #42" not in body
