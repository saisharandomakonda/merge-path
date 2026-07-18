"""Cheap live checks before spending an engagement run on an issue."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.db.models import Issue, IssueComment, Repository, User
from app.log_bus import emit_log
from app.services.engagement_policy import (
    historical_feedback_block_reason,
    repository_policy_block_reason,
)
from app.services.github_client import GitHubClient, GitHubError
from app.utils.logging import get_logger

_log = get_logger(__name__)

_BLOCKING_LABELS = {
    "blocked",
    "by design",
    "cannot reproduce",
    "duplicate",
    "invalid",
    "needs author feedback",
    "needs more info",
    "needs reproduction",
    "needs repro",
    "not planned",
    "question",
    "wontfix",
    "won't fix",
}

_NON_BUG_INTENT_LABELS = {
    "discussion",
    "enhancement",
    "feature",
    "feature request",
    "idea",
    "proposal",
    "question",
    "support",
    "usage",
}

_BUG_INTENT_LABELS = {
    "bug",
    "bugfix",
    "crash",
    "defect",
    "regression",
    "type: bug",
}

_FEATURE_TITLE_RE = re.compile(
    r"^\s*(?:\[?\s*feat(?:ure)?\s*\]?|feature request|enhancement|proposal|idea)\b",
    re.IGNORECASE,
)
_SUPPORT_TITLE_RE = re.compile(
    r"\b(?:how do i|how to|is it possible|can we|could we|would it be possible|"
    r"add support for|support for)\b",
    re.IGNORECASE,
)
_BUG_EVIDENCE_RE = re.compile(
    r"\b(?:traceback|stack ?trace|exception|error|valueerror|typeerror|"
    r"fail(?:s|ed|ing)?|crash(?:es|ed|ing)?|hang(?:s|ing)?|throw(?:s|ing)?)\b",
    re.IGNORECASE,
)
_REPRO_EVIDENCE_RE = re.compile(
    r"\b(?:steps to reproduce|to reproduce|reproduction|minimal repro|reproducer|"
    r"expected|actual|when i|after i|logs?:|command)\b",
    re.IGNORECASE,
)

_MAX_PRECONTACT_COMMENTS = 15


@dataclass(frozen=True)
class PreflightDecision:
    ok: bool
    reason: str | None = None
    terminal: bool = False


def user_logins(db: Session, gh: GitHubClient | None = None) -> set[str]:
    """Best-effort set of GitHub logins that represent this Mergepath user."""
    logins = {
        login.lower()
        for (login,) in db.query(User.github_username).filter(User.github_username.isnot(None))
        if login
    }
    if logins or gh is None:
        return logins
    try:
        login = (gh.get_authenticated_user().get("login") or "").strip().lower()
    except GitHubError:
        login = ""
    return {login} if login else set()


def prefilter_engagement_candidate(
    db: Session,
    issue: Issue,
    *,
    run_id: int | None = None,
) -> PreflightDecision:
    """Cheap local gate before spending GitHub/Codex work on a candidate.

    The live scheduler is round-robin, so repeatedly queuing feature/support
    issues can starve stronger bug reports in later repos. Terminal local skips
    are persisted here so a weak candidate does not consume every future sweep.
    """
    labels = _label_names(issue.labels or [])
    has_bug_label = _has_bug_intent_label(labels)
    non_bug_labels = labels & _NON_BUG_INTENT_LABELS
    title = issue.title or ""

    if non_bug_labels and not has_bug_label:
        return _skip(
            db,
            issue,
            "prefilter_feature_or_support",
            terminal=True,
            run_id=run_id,
        )
    if _FEATURE_TITLE_RE.search(title) and not has_bug_label:
        return _skip(
            db,
            issue,
            "prefilter_feature_or_support",
            terminal=True,
            run_id=run_id,
        )
    if _SUPPORT_TITLE_RE.search(title) and not has_bug_label:
        return _skip(
            db,
            issue,
            "prefilter_feature_or_support",
            terminal=True,
            run_id=run_id,
        )
    if not has_bug_label and _candidate_evidence_hits(issue) < 2:
        return _skip(
            db,
            issue,
            "prefilter_low_bug_evidence",
            terminal=True,
            run_id=run_id,
        )
    return PreflightDecision(ok=True)


def preflight_issue(
    db: Session,
    *,
    repo: Repository,
    issue: Issue,
    gh: GitHubClient,
    our_logins: Iterable[str] | None = None,
    run_id: int | None = None,
) -> PreflightDecision:
    """Return whether an issue is still safe and worth first-contacting.

    Terminal skips are persisted on the issue so they are not retried forever.
    Transient GitHub errors only skip the current attempt.
    """
    existing_attempt = (
        db.query(IssueComment)
        .filter(
            IssueComment.issue_id == issue.id,
            IssueComment.kind == "first_contact",
            IssueComment.status.in_(("posted", "skipped")),
        )
        .first()
    )
    if existing_attempt is not None:
        return _skip(
            db,
            issue,
            "preflight_existing_first_contact_attempt",
            terminal=True,
            run_id=run_id,
        )

    policy_block = repository_policy_block_reason(repo)
    feedback_block = historical_feedback_block_reason(db, repo.id)
    block_reason = policy_block or feedback_block
    if block_reason:
        repo.paused = True
        repo.pause_reason = block_reason
        return _skip(
            db,
            issue,
            f"preflight_{block_reason}",
            terminal=True,
            run_id=run_id,
        )

    full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
    try:
        payload = gh.get_issue(full_name, issue.github_number)
    except GitHubError as exc:
        if exc.status == 404:
            return _skip(db, issue, "preflight_issue_not_found", terminal=True, run_id=run_id)
        reason = f"preflight_github_error:{exc.code}"
        _log.warning("issue preflight failed for %s#%s: %s", full_name, issue.github_number, reason)
        if run_id is not None:
            emit_log(run_id, "warn", reason, stage="preflight")
        return PreflightDecision(ok=False, reason=reason, terminal=False)

    issue.github_state = payload.get("state") or issue.github_state
    if payload.get("html_url"):
        issue.github_url = payload.get("html_url")

    if payload.get("state") != "open":
        return _skip(db, issue, "preflight_issue_not_open", terminal=True, run_id=run_id)
    if payload.get("locked"):
        return _skip(db, issue, "preflight_issue_locked", terminal=True, run_id=run_id)

    assignees = [
        (a.get("login") or "").lower()
        for a in (payload.get("assignees") or [])
        if isinstance(a, dict)
    ]
    if assignees:
        return _skip(db, issue, "preflight_issue_assigned", terminal=True, run_id=run_id)

    labels = _label_names(payload.get("labels") or issue.labels or [])
    issue.labels = sorted(labels) if labels else issue.labels
    if labels & _BLOCKING_LABELS:
        return _skip(db, issue, "preflight_blocking_label", terminal=True, run_id=run_id)

    comment_count = int(payload.get("comments") or 0)
    if comment_count > _MAX_PRECONTACT_COMMENTS:
        return _skip(db, issue, "preflight_thread_too_busy", terminal=True, run_id=run_id)

    logins = {login.lower() for login in (our_logins or []) if login}
    if not logins:
        logins = user_logins(db, gh)
    if logins and comment_count:
        try:
            comments = gh.list_issue_comments(full_name, issue.github_number)
        except GitHubError as exc:
            reason = f"preflight_comments_error:{exc.code}"
            if run_id is not None:
                emit_log(run_id, "warn", reason, stage="preflight")
            return PreflightDecision(ok=False, reason=reason, terminal=False)
        for comment in comments:
            login = ((comment.get("user") or {}).get("login") or "").lower()
            if login in logins:
                return _skip(
                    db,
                    issue,
                    "preflight_existing_github_comment",
                    terminal=True,
                    run_id=run_id,
                )

    db.commit()
    return PreflightDecision(ok=True)


def _label_names(labels: list | tuple) -> set[str]:
    out: set[str] = set()
    for label in labels:
        if isinstance(label, dict):
            name = label.get("name")
        else:
            name = str(label)
        if name:
            out.add(str(name).strip().lower())
    return out


def _has_bug_intent_label(labels: set[str]) -> bool:
    for label in labels:
        if label in _BUG_INTENT_LABELS:
            return True
        if label.endswith(": bug") or label.endswith("/bug") or label.endswith("-bug"):
            return True
    return False


def _candidate_evidence_hits(issue: Issue) -> int:
    title = issue.title or ""
    body = issue.body or ""
    text = f"{title}\n{body}"
    lowered = text.lower()
    hits = 0
    if _BUG_EVIDENCE_RE.search(text):
        hits += 1
    if _REPRO_EVIDENCE_RE.search(text):
        hits += 1
    if "expected" in lowered and "actual" in lowered:
        hits += 1
    if "```" in text or re.search(r"`[^`]+`", text):
        hits += 1
    if len(body.split()) >= 50:
        hits += 1
    return hits


def _skip(
    db: Session,
    issue: Issue,
    reason: str,
    *,
    terminal: bool,
    run_id: int | None,
) -> PreflightDecision:
    if terminal:
        issue.status = "abandoned"
        issue.abandon_reason = reason
    db.commit()
    if run_id is not None:
        emit_log(run_id, "info", f"preflight skipped issue: {reason}", stage="preflight")
    _log.info("issue %s skipped by preflight (%s)", issue.id, reason)
    return PreflightDecision(ok=False, reason=reason, terminal=terminal)
