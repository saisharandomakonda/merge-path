"""PR title + body generation, then opening the PR via the GitHub API.

Uses the OpenAI Chat API to draft the title + body, validates the output, and
falls back to a deterministic template if the LLM fails twice. Idempotent:
an existing PR for the branch is updated rather than duplicated.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db.models import (
    FixPlan,
    Issue,
    NoBrainerOpportunity,
    Patch,
    PullRequest,
    Repository,
    RepositoryPRPatterns,
)
from app.db.session import session_scope
from app.log_bus import emit_log
from app.services import openai_client


def validate_pr(title: str, body: str, issue_number: int | None) -> tuple[bool, str | None]:
    """Keep only structural local-draft checks; style review belongs to M3."""

    del issue_number
    if not title or not title.strip():
        return False, "title_length"
    if not body or not body.strip():
        return False, "empty_body"
    return True, None


def validation_line(db, patch: Patch | None) -> str:
    """State exactly what was checked locally — nothing more.

    The template used to print ``Validation: <test command>`` whether or not
    that command had ever run. Since a patch may now ship when the sandbox
    cannot build the project's toolchain, that line would have asserted a test
    run that never happened. Report the recorded results or say nothing.
    """
    from app.db.models import ValidationResult

    if patch is None:
        return ""
    rows = (
        db.query(ValidationResult)
        .filter(ValidationResult.patch_id == patch.id)
        .order_by(ValidationResult.id.desc())
        .all()
    )
    # "Passed" is not the same fact as "compared against a baseline". A run
    # that passed only because we could not establish a baseline proves
    # nothing, and saying otherwise is a claim beyond the recorded evidence.
    unproven = {"baseline_unavailable", "lint_baseline_unavailable"}
    claims: list[str] = []
    for row in rows:
        reason = str(row.stderr or "")
        if not row.passed or reason in unproven:
            continue
        if row.command == "test":
            if reason.startswith("tests_not_runnable_locally"):
                continue  # never claim a suite we could not run
            if row.command_text and "(not run)" not in row.command_text:
                claims.append(f"Ran `{row.command_text}` locally with no new failures.")
        elif row.command == "lint" and row.command_text:
            claims.append(f"`{row.command_text}` reports no new findings on the changed files.")
        if len(claims) == 2:
            break
    return "\n".join(claims)


def _deterministic(title_pattern: str, issue: Issue | None, plan: FixPlan | None,
                   patch: Patch | None, test_command: str) -> tuple[str, str]:
    title_text = (issue.title if issue else "") or "fix"
    title_text = title_text.lower().strip()
    if title_pattern == "fix(<scope>): <desc>":
        title = f"fix: {title_text[:60]}"
    elif title_pattern == "[<scope>] <desc>":
        title = f"[fix] {title_text[:60]}"
    else:
        title = title_text[:70]
    if len(title) > 70:
        title = title[:70]
    del test_command  # claims about validation come from recorded results only
    files = (patch.files_modified or []) if patch else []
    approach = (plan.approach if plan else "") or "Smallest change that addresses the reported behavior."
    cause = (plan.root_cause if plan else "") or "See the linked issue."
    body = f"{approach}\n\nEvidence: {cause}\n"
    if files:
        body += f"Files changed: {', '.join(f'`{f}`' for f in files[:5])}\n"
    return title, body


_PR_SYSTEM = (
    "Write an evidence-first GitHub pull request title and body for an OSS contribution. "
    "Use only supplied facts, match observed repository conventions when present, "
    "and do not make promises or invent validation. There is no fixed heading, "
    "word-count, phrase, or closing-line template. Output strict JSON ONLY: "
    "{\"title\": ..., \"body\": ...}."
)


def _draft_with_openai(
    title_pattern: str, issue: Issue | None, plan: FixPlan | None, patch: Patch | None
) -> tuple[str, str] | None:
    user = (
        f"Repo title pattern observed: `{title_pattern}`.\n"
        f"Issue: #{issue.github_number if issue else 0} — {issue.title if issue else ''}\n"
        f"Root cause: {(plan.root_cause if plan else '') or ''}\n"
        f"Approach: {(plan.approach if plan else '') or ''}\n"
        f"Files modified: {(patch.files_modified or []) if patch else []}\n"
        f"LOC: +{(patch.loc_added if patch else 0) or 0} / "
        f"-{(patch.loc_removed if patch else 0) or 0}\n"
    )
    stub = json.dumps({
        "title": "fix: address the issue",
        "body": (
            "Small tested fix for the reported behavior. "
            "Validation details are recorded in the evidence bundle."
        ),
    })
    text = openai_client.chat(
        system=_PR_SYSTEM, user=user, max_tokens=600, temperature=0.2, stub=stub,
    )
    if not text:
        return None
    try:
        data = json.loads(text)
        return data.get("title", ""), data.get("body", "")
    except Exception:
        return None


def _buffer_window(median_review_hours: float | None) -> tuple[datetime, datetime]:
    multiplier = settings.buffer_multiplier
    if median_review_hours and median_review_hours > 0:
        hours = median_review_hours * multiplier
    else:
        hours = settings.buffer_min_days * 24
    days = hours / 24
    days = max(settings.buffer_min_days, min(settings.buffer_max_days, days))
    now = datetime.now(timezone.utc)
    buf = now + timedelta(days=days)
    grace = buf + timedelta(days=settings.grace_days)
    return buf, grace


DISCLOSURE_MARKER = "AI assistance disclosure"
_DISCLOSURE_BLOCK = (
    "\n\n---\n\n"
    f"**{DISCLOSURE_MARKER} (per CONTRIBUTING):** this change was prepared with AI "
    "assistance and verified locally against the repository's own tests before "
    "submission."
)


def body_has_disclosure(body: str | None) -> bool:
    """True when a PR body already carries an AI-assistance disclosure."""
    if not body:
        return False
    lowered = body.lower()
    return "ai assistance" in lowered or "ai-assisted" in lowered or "ai-generated" in lowered


def apply_repo_disclosure(db, *, repo_id: int, body: str) -> str:
    """Left deliberately inert: bodies are never rewritten to add a disclosure.

    Repositories that require an AI-assistance notice are now refused outright
    by the contribution decider (``repo_requires_ai_disclosure``), so nothing
    should reach this point needing one. If something ever does, the reviewer
    escalates it to human review — which is the correct fail-safe. Silently
    injecting the notice here would be the one outcome nobody wants: content
    posted under rules it does not actually follow.
    """
    del db, repo_id
    return body


def draft_for_issue(repo_id: int, issue_id: int, run_id: int) -> None:
    """Persist a local PR draft; M2 never calls GitHub from this service."""
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        plan = db.query(FixPlan).filter(FixPlan.issue_id == issue.id).order_by(FixPlan.id.desc()).first() if issue else None
        patch = db.query(Patch).filter(Patch.issue_id == issue.id).order_by(Patch.id.desc()).first() if issue else None
        patterns = db.query(RepositoryPRPatterns).filter(RepositoryPRPatterns.repo_id == repo_id).first() if repo else None
        pr = db.query(PullRequest).filter(
            PullRequest.repo_id == repo_id, PullRequest.issue_id == issue_id
        ).first() if repo and issue else None
        if not repo or not issue or not pr:
            return

        title_pattern = (patterns.title_pattern if patterns else None) or "plain"
        test_command = ""
        if repo.profile and repo.profile.test_commands:
            test_command = repo.profile.test_commands[0]

        title_body: tuple[str, str] | None = None
        for attempt in range(2):
            cand = _draft_with_openai(title_pattern, issue, plan, patch)
            if cand is None:
                continue
            ok, reason = validate_pr(cand[0], cand[1], issue.github_number)
            if ok:
                title_body = cand
                break
            emit_log(run_id, "warn", f"pr draft attempt {attempt+1} invalid: {reason}", stage="open_pr")

        if title_body is None:
            title_body = _deterministic(title_pattern, issue, plan, patch, test_command)
        title, body = title_body
        checked = validation_line(db, patch)
        if checked:
            body = body.rstrip() + "\n\n" + checked + "\n"

        median_hours = float(patterns.median_review_hours) if patterns and patterns.median_review_hours else None
        buf, grace = _buffer_window(median_hours)

        pr.title = title
        pr.body = body
        pr.buffer_until = buf
        pr.grace_until = grace
        pr.status = "draft"
        emit_log(run_id, "info", "PR draft prepared locally", stage="draft_proposal")

        issue.status = "proposal_ready"
        db.commit()
    finally:
        db.close()


def open_for_issue(repo_id: int, issue_id: int, run_id: int) -> None:
    """Compatibility alias that now creates a local draft only."""

    draft_for_issue(repo_id, issue_id, run_id)


def draft_for_no_brainer(repo_id: int, nb_id: int, run_id: int) -> None:
    """Persist a no-brainer local draft; M2 never calls GitHub here."""
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        nb = db.query(NoBrainerOpportunity).filter(NoBrainerOpportunity.id == nb_id).first()
        pr = db.query(PullRequest).filter(
            PullRequest.repo_id == repo_id, PullRequest.no_brainer_id == nb_id
        ).first() if repo and nb else None
        if not repo or not nb or not pr:
            return

        title = f"docs: {(nb.summary or 'documentation update')[:60].lower()}"
        # No "How tested" section: this path runs no commands, and the old
        # template asserted a fresh-clone walkthrough that never happened.
        body = (
            f"## What changed\n\n"
            f"{nb.proposed_change}\n\n"
            f"## Why\n\n"
            f"{nb.summary or 'Friction noticed while reading the setup docs.'}\n"
        )
        pr.title = title
        pr.body = body
        buf, grace = _buffer_window(None)
        pr.buffer_until = buf
        pr.grace_until = grace
        pr.status = "draft"
        emit_log(run_id, "info", "no-brainer PR draft prepared locally", stage="draft_proposal")

        nb.status = "proposal_ready"
        nb.pr_id = pr.id
        db.commit()
    finally:
        db.close()


def open_for_no_brainer(repo_id: int, nb_id: int, run_id: int) -> None:
    """Compatibility alias that now creates a local draft only."""

    draft_for_no_brainer(repo_id, nb_id, run_id)
