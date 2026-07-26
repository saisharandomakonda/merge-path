"""WP5: parse a repository's stated contribution rules into structured rows.

Reads CONTRIBUTING (root and .github/) through the single GitHub boundary and
extracts the conditions every downstream layer must respect: AI-contribution
policy, claim-first conventions, test/sign-off requirements, and whether
external PRs are invited at all.  Results are upserted into the existing
``contribution_rules`` table (scope="repo") so the decider and reviewers can
consult them without re-fetching.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import ContributionRule, Repository
from app.services.github_client import GitHubClient
from app.utils.logging import get_logger

_log = get_logger(__name__)

RULES_PARSER_VERSION = "rules-parser-v1"

_CONTRIBUTING_PATHS = (
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    "docs/CONTRIBUTING.md",
    "CONTRIBUTING.rst",
)

_AI_DISALLOW_HINTS = (
    "no ai-generated",
    "no llm-generated",
    "ai-generated contributions are not",
    "llm contributions are not",
    "do not use ai",
    "ai tools are not permitted",
    "reject ai-generated",
)
_AI_DISCLOSE_HINTS = (
    "must be disclosed",
    "disclose the use of ai",
    "ai assistance" ,
    "disclose that as well",
    "ai-assisted contributions must",
)
_CLAIM_FIRST_HINTS = (
    "comment on the issue before",
    "ask to be assigned",
    "wait for the issue to be assigned",
    "claim the issue",
    "get the issue assigned",
)
_SIGNOFF_HINTS = ("signed-off-by", "sign-off", "developer certificate of origin", "dco")
_TESTS_REQUIRED_HINTS = (
    "must include tests",
    "prs require tests",
    "add tests for",
    "tests are required",
)
_PR_UNWELCOME_HINTS = (
    "we do not accept pull requests",
    "not accepting pull requests",
    "pull requests are not accepted",
    "external contributions are not",
)


def parse_contributing_text(text: str) -> dict[str, Any]:
    """Pure extraction of rule flags from CONTRIBUTING content."""
    lowered = re.sub(r"\s+", " ", text.lower())

    def _any(hints: tuple[str, ...]) -> bool:
        return any(h in lowered for h in hints)

    ai_policy = "none"
    if _any(_AI_DISALLOW_HINTS):
        ai_policy = "disallowed"
    elif _any(_AI_DISCLOSE_HINTS):
        ai_policy = "disclosure_required"
    return {
        "ai_policy": ai_policy,
        "claim_first": _any(_CLAIM_FIRST_HINTS),
        "signoff_required": _any(_SIGNOFF_HINTS),
        "tests_required": _any(_TESTS_REQUIRED_HINTS),
        "prs_unwelcome": _any(_PR_UNWELCOME_HINTS),
    }


def sync_repo_rules(db: Session, repo: Repository, client: GitHubClient) -> dict[str, Any]:
    """Fetch, parse, and upsert the repo's stated rules; returns the flags."""
    full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
    text: str | None = None
    source_path: str | None = None
    for path in _CONTRIBUTING_PATHS:
        text = client.get_file(full_name, path)
        if text:
            source_path = path
            break
    flags = parse_contributing_text(text) if text else {
        "ai_policy": "none",
        "claim_first": False,
        "signoff_required": False,
        "tests_required": False,
        "prs_unwelcome": False,
    }
    rule_value = {**flags, "source_path": source_path, "parser": RULES_PARSER_VERSION}

    existing = (
        db.query(ContributionRule)
        .filter(
            ContributionRule.scope == "repo",
            ContributionRule.repo_id == repo.id,
            ContributionRule.rule_type == "stated_rules",
        )
        .first()
    )
    if existing is None:
        db.add(
            ContributionRule(
                scope="repo",
                repo_id=repo.id,
                rule_type="stated_rules",
                rule_text=(source_path or "no contributing file found"),
                rule_value=rule_value,
                priority=100,
                active=True,
            )
        )
    else:
        existing.rule_value = rule_value
        existing.rule_text = source_path or existing.rule_text
        existing.active = True
    db.flush()
    _log.info("repo_rules_synced", extra={"repo_id": repo.id, "flags": flags})
    return flags


def stated_rules_for_repo(db: Session, repo_id: int) -> dict[str, Any] | None:
    """The parsed flags for a repo, or None if never synced."""
    row = (
        db.query(ContributionRule)
        .filter(
            ContributionRule.scope == "repo",
            ContributionRule.repo_id == repo_id,
            ContributionRule.rule_type == "stated_rules",
            ContributionRule.active.is_(True),
        )
        .first()
    )
    return dict(row.rule_value) if row and row.rule_value else None
