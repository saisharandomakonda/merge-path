"""Issue-level investigation and autonomous comment gate."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.config import settings
from app.db.models import Issue, IssueInvestigation, Repository, User
from app.db.session import session_scope
from app.log_bus import emit_log
from app.services import issue_evidence, repo_understanding
from app.services.engagement_policy import public_comment_value_gate
from app.services.github_client import GitHubClient, GitHubError

_BLOCKING_LABELS = {
    "duplicate",
    "wontfix",
    "won't fix",
    "invalid",
    "question",
    "discussion",
    "needs-info",
    "needs info",
}
_MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
_REJECTION_HINTS = (
    "duplicate",
    "won't fix",
    "wontfix",
    "not planned",
    "out of scope",
    "not accepting",
    "already fixed",
    "closing this",
)
_GO_AHEAD_HINTS = (
    "pr welcome",
    "pull request welcome",
    "happy to review",
    "sounds good",
    "go ahead",
    "please send a pr",
)
_INFO_NEEDED_HINTS = (
    "needs more info",
    "need more info",
    "can you provide",
    "please provide",
    "reproduction",
    "minimal repro",
)
_PR_LINK_RE = re.compile(
    r"github\.com/[^/\s]+/[^/\s]+/pull/(\d+)|(?:pull request|pr)\s*#(\d+)",
    re.IGNORECASE,
)


def _safe_issue_fetch(gh: GitHubClient, full_name: str, number: int) -> dict[str, Any]:
    try:
        data = gh.get_issue(full_name, number)
        return data if isinstance(data, dict) else {}
    except GitHubError:
        return {}


def _safe_comments_fetch(gh: GitHubClient, full_name: str, number: int) -> list[dict[str, Any]]:
    try:
        comments = gh.list_issue_comments(full_name, number)
        return comments if isinstance(comments, list) else []
    except GitHubError:
        return []


def _comment_summary(comments: list[dict[str, Any]]) -> dict[str, Any]:
    maintainer_comments: list[dict[str, Any]] = []
    stances: list[str] = []
    for comment in comments:
        association = str(comment.get("author_association") or "").upper()
        body = str(comment.get("body") or "")
        low = body.lower()
        if association in _MAINTAINER_ASSOCIATIONS:
            if any(hint in low for hint in _REJECTION_HINTS):
                stances.append("rejection")
            elif any(hint in low for hint in _GO_AHEAD_HINTS):
                stances.append("go_ahead")
            elif any(hint in low for hint in _INFO_NEEDED_HINTS):
                stances.append("needs_info")
            else:
                stances.append("neutral")
            maintainer_comments.append(
                {
                    "author": (comment.get("user") or {}).get("login"),
                    "association": association,
                    "created_at": comment.get("created_at"),
                    "stance": stances[-1],
                    "excerpt": body[:500],
                }
            )
    return {
        "total_comments": len(comments),
        "maintainer_comment_count": len(maintainer_comments),
        "maintainer_stances": stances,
        "maintainer_comments": maintainer_comments[:5],
    }


def _linked_pr_refs(issue_body: str | None, comments: list[dict[str, Any]]) -> list[str]:
    text_parts = [issue_body or ""]
    text_parts.extend(str(comment.get("body") or "") for comment in comments)
    refs: list[str] = []
    for text in text_parts:
        for match in _PR_LINK_RE.finditer(text):
            ref = match.group(1) or match.group(2)
            if ref and ref not in refs:
                refs.append(ref)
    return refs[:10]


def _labels(issue: Issue, issue_data: dict[str, Any]) -> list[str]:
    if isinstance(issue.labels, list) and issue.labels:
        return [str(label) for label in issue.labels]
    labels = issue_data.get("labels") or []
    return [str(label.get("name") if isinstance(label, dict) else label) for label in labels]


def _assignees(issue_data: dict[str, Any]) -> list[str]:
    raw = issue_data.get("assignees") or []
    if raw:
        return [str((item or {}).get("login") or item) for item in raw]
    assignee = issue_data.get("assignee")
    if assignee:
        return [str((assignee or {}).get("login") or assignee)]
    return []


def _decide(payload: dict[str, Any]) -> tuple[str, str, float]:
    issue = payload["issue"]
    comments = payload["comments"]
    labels = {label.lower() for label in issue["labels"]}
    repo_understanding_present = bool(payload["repo_understanding"])
    evidence = payload.get("evidence") or {}
    public_gate = payload.get("public_comment_gate") or {}
    confidence = float(issue.get("engageability_confidence") or 0)

    if issue.get("state") and issue["state"] != "open":
        return "skip", "issue_not_open", min(confidence, 0.2)
    if issue.get("locked"):
        return "skip", "issue_locked", min(confidence, 0.2)
    if issue["assignees"]:
        return "skip", "issue_assigned", min(confidence, 0.3)
    if labels & _BLOCKING_LABELS:
        return "skip", "blocking_label", min(confidence, 0.3)
    if payload["linked_pr_refs"] and not settings.volume_mode:
        # Volume mode: an existing PR blocks a *competing PR* downstream in the
        # decider, but a short evidence comment alongside it is still allowed.
        return "skip", "linked_pr_or_duplicate_ref", min(confidence, 0.4)
    if "rejection" in comments["maintainer_stances"]:
        return "skip", "maintainer_rejected_or_closed_direction", min(confidence, 0.3)
    if "needs_info" in comments["maintainer_stances"]:
        return "skip", "maintainer_needs_more_info", min(confidence, 0.5)
    if confidence < settings.min_engageability_confidence:
        return "skip", "engageability_below_threshold", confidence
    if not repo_understanding_present:
        return "skip", "missing_repo_understanding", min(confidence, 0.5)
    if issue["body_word_count"] < 15:
        return "skip", "issue_body_too_thin", min(confidence, 0.4)
    if comments["total_comments"] > 15 and "go_ahead" not in comments["maintainer_stances"]:
        return "skip", "thread_too_complex_without_signal", min(confidence, 0.6)
    if not public_gate.get("allowed"):
        if settings.volume_mode and settings.evidence_comments_enabled:
            # Partial evidence is still worth one honest comment; the comment
            # text states only what was actually checked (built in the decider).
            return "comment", "partial_evidence_report", min(confidence, 0.6)
        return "skip", "no_verified_public_value", min(confidence, 0.6)
    if float(evidence.get("strength_score") or 0) < 0.45:
        return "comment", "clear_issue_but_weak_code_evidence", min(confidence, 0.75)
    return "comment", "enough_evidence_for_first_contact", confidence


def _markdown(payload: dict[str, Any], decision: str, reason: str, confidence: float) -> str:
    issue = payload["issue"]
    comments = payload["comments"]
    repo = payload["repo_understanding"]
    evidence = payload.get("evidence") or {}
    lines = [
        f"# Issue Investigation: #{issue['number']} {issue['title'] or ''}".rstrip(),
        "",
        "## Decision",
        f"- Decision: {decision}",
        f"- Reason: {reason}",
        f"- Confidence: {confidence:.2f}",
        "",
        "## Issue",
        f"- State: {issue.get('state') or 'unknown'}",
        f"- Labels: {', '.join(issue['labels']) if issue['labels'] else 'none'}",
        f"- Assignees: {', '.join(issue['assignees']) if issue['assignees'] else 'none'}",
        f"- Body words: {issue['body_word_count']}",
        "",
        "## Thread",
        f"- Comments: {comments['total_comments']}",
        f"- Maintainer comments: {comments['maintainer_comment_count']}",
        f"- Maintainer stances: {comments['maintainer_stances'] or []}",
        f"- Linked PR refs: {payload['linked_pr_refs'] or []}",
        "",
        "## Evidence",
        f"- Strength: {evidence.get('strength') or 'unknown'} ({evidence.get('strength_score')})",
        f"- Candidate files: {[item.get('path') for item in evidence.get('candidate_files', [])]}",
        f"- Command attempts: {[item.get('command') for item in evidence.get('command_attempts', [])]}",
        f"- Public value gate: {payload.get('public_comment_gate') or {}}",
        "",
        "## Repo Context",
        f"- Repo understanding present: {bool(repo)}",
    ]
    if repo:
        identity = repo.get("identity") or {}
        commands = repo.get("commands") or {}
        lines.extend(
            [
                f"- Repo: {identity.get('full_name')}",
                f"- Test commands: {commands.get('test') or []}",
                f"- Risk flags: {repo.get('risk_flags') or []}",
            ]
        )
    return "\n".join(lines) + "\n"


def build(repo_id: int, issue_id: int, run_id: int) -> bool:
    """Build and persist one investigation decision. Returns True to comment."""
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        if not repo or not issue:
            return False

        if not repo.understanding:
            repo_understanding.build(repo_id, run_id)
            db.refresh(repo)

        user = db.query(User).filter(User.id == repo.user_id).first()
        gh = GitHubClient.for_user(user)
        full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
        issue_data = _safe_issue_fetch(gh, full_name, issue.github_number)
        comments = _safe_comments_fetch(gh, full_name, issue.github_number)
        labels = _labels(issue, issue_data)
        body = issue.body or issue_data.get("body") or ""
        evidence = issue_evidence.collect(
            repo,
            issue,
            gh=gh,
            issue_body=body,
            comments=comments,
            run_id=run_id,
        )
        public_gate = public_comment_value_gate(issue, evidence)

        payload = {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "repo_id": repo.id,
            "issue": {
                "id": issue.id,
                "number": issue.github_number,
                "title": issue.title or issue_data.get("title"),
                "url": issue.github_url or issue_data.get("html_url"),
                "state": issue_data.get("state") or issue.github_state or "open",
                "locked": bool(issue_data.get("locked")),
                "labels": labels,
                "assignees": _assignees(issue_data),
                "eligibility_verdict": issue.eligibility_verdict,
                "filter_reason": issue.filter_reason,
                "score": issue.score,
                "body_word_count": len(str(body).split()),
                "engageability_confidence": float(issue.reproducibility_confidence or 0),
                "repro_checks": issue.repro_checks or {},
            },
            "comments": _comment_summary(comments),
            "linked_pr_refs": _linked_pr_refs(body, comments),
            "evidence": evidence,
            "public_comment_gate": public_gate,
            "repo_understanding": (repo.understanding.structured if repo.understanding else None),
        }
        decision, reason, confidence = _decide(payload)
        payload["decision"] = {
            "value": decision,
            "reason": reason,
            "confidence": confidence,
        }

        row = IssueInvestigation(
            issue_id=issue.id,
            run_id=run_id,
            structured=payload,
            markdown_summary=_markdown(payload, decision, reason, confidence),
            decision=decision,
            decision_reason=reason,
            confidence=confidence,
            source_manifest={
                "sources": [
                    "issues",
                    "issue_comments_api",
                    "github_issue_api",
                    "repository_understanding",
                    "local_code_evidence",
                ],
                "comment_count": len(comments),
                "repo_understanding_present": bool(repo.understanding),
                "candidate_file_count": len(evidence.get("candidate_files") or []),
                "command_attempt_count": len(evidence.get("command_attempts") or []),
                "public_comment_allowed": public_gate["allowed"],
                "public_value_type": public_gate["value_type"],
            },
        )
        db.add(row)
        db.commit()

        emit_log(
            run_id,
            "info" if decision == "comment" else "warn",
            f"issue investigation: decision={decision} confidence={confidence:.2f} reason={reason}",
            stage="investigate_issue",
        )
        return decision == "comment"
    finally:
        db.close()
