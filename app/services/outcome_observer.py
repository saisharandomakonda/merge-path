"""Read-only GitHub outcome observation, labels, and follow-through SLA state.

This service deliberately has no GitHub mutation methods. It preserves a
redacted immutable fact for each GitHub revision, attaches a versioned
deterministic label, and derives a local action queue from invitations and
review requests.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    FollowThroughTask,
    Issue,
    IssueComment,
    ObservedEvent,
    OutcomeLabel,
    PullRequest,
    Repository,
    User,
)
from app.db.session import session_scope
from app.services.action_ledger import canonical_hash, redact_for_storage
from app.services.engagement_results import build_results_dashboard
from app.services.github_client import GitHubClient, GitHubError
from app.services.reply_signals import classify_reply, mentions_login
from app.utils.logging import get_logger

_log = get_logger(__name__)

TAXONOMY_VERSION = "m4-outcomes-v1"
OBSERVER_VERSION = "m4-observer-v1"
_MAINTAINER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_GOOD_REPLY_LABELS = frozenset({"explicit_go_ahead", "positive_feedback"})
_TASK_ACTIONS = frozenset({"open_pr", "reply_to_review", "pause_repo"})
_BOT_LOGINS = frozenset({"dependabot", "github-actions", "renovate", "codecov"})


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _parse_timestamp(value: Any, *, default: datetime | None = None) -> datetime:
    if isinstance(value, datetime):
        return _aware(value) or _utcnow()
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            return _aware(parsed) or _utcnow()
        except ValueError:
            pass
    return default or _utcnow()


def _excerpt(value: Any, *, limit: int = 800) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = re.sub(r"\s+", " ", value).strip()
    if not normalized:
        return None
    return normalized if len(normalized) <= limit else normalized[: limit - 3] + "..."


def _comment_login(payload: dict[str, Any]) -> str | None:
    user = payload.get("user")
    raw = user.get("login") if isinstance(user, dict) else None
    return str(raw).strip() if raw else None


def _comment_kind(payload: dict[str, Any], association: str) -> str:
    login = (_comment_login(payload) or "").lower()
    user = payload.get("user")
    user_type = str(user.get("type") or "").lower() if isinstance(user, dict) else ""
    if user_type == "bot" or login.endswith("[bot]") or login in _BOT_LOGINS:
        return "bot"
    return "maintainer" if association in _MAINTAINER_ASSOCIATIONS else "contributor"


def _action_for_signal(action: str) -> str:
    return {"review_reply": "reply_to_review"}.get(action, action)


def _has_local_contributor_context(db: Session, issue_id: int) -> bool:
    """True when we actually acted on this thread (legacy or gateway path)."""

    if (
        db.query(IssueComment.id)
        .filter(IssueComment.issue_id == issue_id, IssueComment.status == "posted")
        .first()
        is not None
    ):
        return True
    from app.db.models import ActionProposal, PublicAction

    return (
        db.query(PublicAction.id)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            ActionProposal.issue_id == issue_id,
            PublicAction.status == "succeeded",
        )
        .first()
        is not None
    )


def record_observed_event(
    db: Session,
    *,
    source: str,
    event_type: str,
    subject_external_id: str,
    raw_payload: dict[str, Any],
    occurred_at: datetime,
    repo_id: int | None = None,
    issue_id: int | None = None,
    pr_id: int | None = None,
) -> ObservedEvent:
    """Append a redacted immutable GitHub revision and supersede older revisions."""

    if source not in {"github", "pipeline"}:
        raise ValueError("unsupported observed-event source")
    clean_payload = redact_for_storage(raw_payload)
    payload_hash = canonical_hash(clean_payload)
    external_id = f"{subject_external_id}@{payload_hash[:16]}"
    existing = (
        db.query(ObservedEvent)
        .filter(
            ObservedEvent.source == source,
            ObservedEvent.event_type == event_type,
            ObservedEvent.external_id == external_id,
        )
        .first()
    )
    now = _utcnow()
    if existing is not None:
        existing.is_current = True
        existing.last_seen_at = now
        db.flush()
        return existing

    (
        db.query(ObservedEvent)
        .filter(
            ObservedEvent.source == source,
            ObservedEvent.event_type == event_type,
            ObservedEvent.subject_external_id == subject_external_id,
            ObservedEvent.is_current.is_(True),
        )
        .update(
            {ObservedEvent.is_current: False, ObservedEvent.last_seen_at: now},
            synchronize_session=False,
        )
    )
    observed = ObservedEvent(
        source=source,
        event_type=event_type,
        external_id=external_id,
        subject_external_id=subject_external_id,
        repo_id=repo_id,
        issue_id=issue_id,
        pr_id=pr_id,
        raw_payload_redacted=clean_payload,
        payload_hash=payload_hash,
        occurred_at=_aware(occurred_at) or now,
        first_seen_at=now,
        last_seen_at=now,
        is_current=True,
    )
    db.add(observed)
    db.flush()
    return observed


def label_observed_event(db: Session, event: ObservedEvent) -> OutcomeLabel:
    """Attach one reproducible M4 classification to an immutable fact."""

    existing = (
        db.query(OutcomeLabel)
        .filter(
            OutcomeLabel.observed_event_id == event.id,
            OutcomeLabel.taxonomy_version == TAXONOMY_VERSION,
            OutcomeLabel.classifier_version == OBSERVER_VERSION,
        )
        .first()
    )
    if existing is not None:
        return existing

    label, reason_codes, action = _classify_event(event)
    outcome = OutcomeLabel(
        observed_event_id=event.id,
        taxonomy_version=TAXONOMY_VERSION,
        classifier_version=OBSERVER_VERSION,
        label=label,
        reason_codes=reason_codes,
        action_required=action,
        confidence=1.0,
    )
    db.add(outcome)
    db.flush()
    if action in _TASK_ACTIONS and event.repo_id is not None:
        _ensure_follow_through_task(db, event=event, label=outcome)
    return outcome


def _classify_event(event: ObservedEvent) -> tuple[str, list[str], str]:
    payload = event.raw_payload_redacted or {}
    if event.event_type == "our_comment_removed":
        # Strongest possible negative outcome: the maintainer (or GitHub spam
        # filtering) took our comment down. Always operator-visible.
        return "our_comment_removed", ["comment_deleted_or_hidden"], "operator"
    if event.event_type in {"issue_comment", "pr_comment"}:
        association = str(payload.get("author_association") or "NONE").upper()
        kind = _comment_kind(payload, association)
        signal = classify_reply(
            str(payload.get("body_excerpt") or ""),
            association,
            kind,
            mentions_us=bool(payload.get("mentions_us")),
        )
        # A generic "please open a PR" can be addressed to another contributor.
        # An issue comment only creates work when it follows our local, posted
        # contact; PR reviews already belong to our tracked PR.
        if event.event_type == "issue_comment" and signal.action_required != "none" and not bool(
            payload.get("has_local_contributor_context")
        ):
            return "unaddressed_maintainer_context", [signal.reason, "not_directed_to_mergepath"], "none"
        return signal.signal, [signal.reason], _action_for_signal(signal.action_required)
    if event.event_type == "pr_review":
        state = str(payload.get("state") or "").upper()
        mapping = {
            "APPROVED": ("pr_approved", ["github_review:approved"], "none"),
            "CHANGES_REQUESTED": (
                "changes_requested",
                ["github_review:changes_requested"],
                "reply_to_review",
            ),
            "COMMENTED": ("review_comment", ["github_review:commented"], "none"),
        }
        return mapping.get(state, ("review_pending", ["github_review:pending"], "none"))
    if event.event_type == "pull_state":
        if bool(payload.get("merged")):
            return "pr_merged", ["github_pull:merged"], "none"
        if str(payload.get("state") or "").lower() == "closed":
            return "pr_closed", ["github_pull:closed"], "none"
        return "pr_open", ["github_pull:open"], "none"
    if event.event_type == "ci_run":
        conclusion = str(payload.get("conclusion") or "").lower()
        if conclusion == "success":
            return "ci_passed", ["github_ci:success"], "none"
        if conclusion in {"failure", "timed_out", "cancelled", "action_required"}:
            return "ci_failed", [f"github_ci:{conclusion}"], "none"
        return "ci_pending", ["github_ci:pending_or_unknown"], "none"
    if event.event_type == "pr_review_request":
        return "review_requested", ["github_pull:requested_reviewer"], "none"
    return "unclassified", [f"unsupported_event:{event.event_type}"], "none"


def _ensure_follow_through_task(
    db: Session,
    *,
    event: ObservedEvent,
    label: OutcomeLabel,
) -> FollowThroughTask:
    existing = (
        db.query(FollowThroughTask)
        .filter(
            FollowThroughTask.source_event_id == event.id,
            FollowThroughTask.action_type == label.action_required,
        )
        .first()
    )
    if existing is not None:
        return existing
    task = FollowThroughTask(
        source_event_id=event.id,
        repo_id=event.repo_id,
        issue_id=event.issue_id,
        pr_id=event.pr_id,
        action_type=label.action_required,
        status="pending",
        reason_codes=label.reason_codes,
        due_at=event.occurred_at + timedelta(hours=settings.follow_through_sla_hours),
        last_evaluated_at=_utcnow(),
    )
    db.add(task)
    db.flush()
    return task


def reconcile_follow_through_tasks(
    db: Session,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fulfil from stored evidence or escalate overdue local work for review."""

    current = _aware(now) or _utcnow()
    counts = {"pending": 0, "fulfilled": 0, "escalated": 0}
    tasks = db.query(FollowThroughTask).filter(FollowThroughTask.status != "fulfilled").all()
    for task in tasks:
        event = db.get(ObservedEvent, task.source_event_id)
        fulfilled_at = _fulfillment_time(db, task=task, source_event=event)
        due_at = _aware(task.due_at) or current
        task.last_evaluated_at = current
        if fulfilled_at is not None and fulfilled_at <= due_at:
            task.status = "fulfilled"
            task.fulfilled_at = fulfilled_at
        elif current >= due_at:
            task.status = "escalated"
            task.escalated_at = current
        counts[task.status] += 1
    db.flush()
    return counts


def _fulfillment_time(
    db: Session,
    *,
    task: FollowThroughTask,
    source_event: ObservedEvent | None,
) -> datetime | None:
    occurred_at = _aware(source_event.occurred_at if source_event is not None else task.created_at) or _utcnow()
    if task.action_type == "open_pr" and task.issue_id is not None:
        pr = (
            db.query(PullRequest)
            .filter(PullRequest.issue_id == task.issue_id, PullRequest.opened_at.is_not(None))
            .order_by(PullRequest.opened_at.asc())
            .first()
        )
        opened_at = _aware(pr.opened_at) if pr is not None else None
        return opened_at if opened_at is not None and opened_at >= occurred_at else None
    if task.action_type == "reply_to_review" and task.issue_id is not None:
        reply = (
            db.query(IssueComment)
            .filter(
                IssueComment.issue_id == task.issue_id,
                IssueComment.status == "posted",
                IssueComment.posted_at.is_not(None),
            )
            .order_by(IssueComment.posted_at.asc())
            .first()
        )
        posted_at = _aware(reply.posted_at) if reply is not None else None
        return posted_at if posted_at is not None and posted_at >= occurred_at else None
    if task.action_type == "pause_repo":
        repo = db.get(Repository, task.repo_id)
        return _utcnow() if repo is not None and repo.paused else None
    return None


def observe_repository_outcomes(
    db: Session,
    *,
    repo: Repository,
    user: User,
    github: GitHubClient,
    only_pr_id: int | None = None,
) -> dict[str, int]:
    """Read current GitHub facts for one repository without issuing any write.

    ``only_pr_id`` narrows the sweep to a single pull request. Event ingress
    uses it to react to a maintainer review within one 5-minute cycle instead
    of waiting for the hourly sweep — the same code path, a second trigger.
    """

    full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
    our_logins = {user.github_username.lower()} if user.github_username else set()
    counts = {"events": 0, "labels": 0, "failed": 0}
    issues = [] if only_pr_id is not None else db.query(Issue).filter(Issue.repo_id == repo.id).all()
    for issue in issues:
        has_local_contributor_context = _has_local_contributor_context(db, issue.id)
        if not has_local_contributor_context:
            # We never acted on this thread, so there is no outcome of ours to
            # observe. Skipping keeps the sweep's API cost proportional to our
            # footprint instead of the repo's issue count (REST quota).
            continue
        try:
            comments = github.list_issue_comments(full_name, issue.github_number)
        except GitHubError as exc:
            counts["failed"] += 1
            _log.warning("outcome observation failed for %s#%s: %s", full_name, issue.github_number, exc.code)
            continue
        seen_subjects: set[str] = set()
        for comment in comments:
            raw_id = comment.get("id")
            if raw_id is None:
                continue
            login = (_comment_login(comment) or "").lower()
            if login and login in our_logins:
                continue
            subject = f"issue-comment:{raw_id}"
            seen_subjects.add(subject)
            body = str(comment.get("body") or "")
            event = record_observed_event(
                db,
                source="github",
                event_type="issue_comment",
                subject_external_id=subject,
                raw_payload={
                    "github_id": str(raw_id),
                    "html_url": comment.get("html_url"),
                    "body_excerpt": _excerpt(body),
                    "created_at": comment.get("created_at"),
                    "updated_at": comment.get("updated_at"),
                    "author_association": comment.get("author_association"),
                    "user": comment.get("user") if isinstance(comment.get("user"), dict) else {},
                    "mentions_us": mentions_login(body, our_logins),
                    "has_local_contributor_context": has_local_contributor_context,
                },
                occurred_at=_parse_timestamp(comment.get("updated_at") or comment.get("created_at")),
                repo_id=repo.id,
                issue_id=issue.id,
            )
            label_observed_event(db, event)
            counts["events"] += 1
            counts["labels"] += 1
        _mark_missing_subjects(
            db,
            repo_id=repo.id,
            event_type="issue_comment",
            seen_subjects=seen_subjects,
            issue_id=issue.id,
        )
        # Commit per thread so the SQLite write lock is held for milliseconds,
        # not for the whole repo sweep with network calls in between (the
        # 2026-07-31 dead-letters were writers timing out behind this txn).
        db.commit()

    pr_query = db.query(PullRequest).filter(PullRequest.repo_id == repo.id)
    if only_pr_id is not None:
        pr_query = pr_query.filter(PullRequest.id == only_pr_id)
    for pr in pr_query.all():
        if pr.upstream_pr_number is None:
            continue
        try:
            pull = github.get_pull(full_name, pr.upstream_pr_number)
            review_comments = github.list_pull_comments(full_name, pr.upstream_pr_number)
            reviews = github.list_pull_reviews(full_name, pr.upstream_pr_number)
        except GitHubError as exc:
            counts["failed"] += 1
            _log.warning("outcome observation failed for %s PR %s: %s", full_name, pr.id, exc.code)
            continue
        pull_event = record_observed_event(
            db,
            source="github",
            event_type="pull_state",
            subject_external_id=f"pull:{pr.upstream_pr_number}",
            raw_payload={
                "number": pr.upstream_pr_number,
                "html_url": pull.get("html_url") or pr.upstream_url,
                "state": pull.get("state"),
                "merged": bool(pull.get("merged")),
                "merged_at": pull.get("merged_at"),
                "closed_at": pull.get("closed_at"),
                "updated_at": pull.get("updated_at"),
                "labels": [label.get("name") for label in pull.get("labels", []) if isinstance(label, dict)],
            },
            occurred_at=_parse_timestamp(pull.get("updated_at") or pull.get("merged_at") or pull.get("closed_at")),
            repo_id=repo.id,
            issue_id=pr.issue_id,
            pr_id=pr.id,
        )
        label_observed_event(db, pull_event)
        counts["events"] += 1
        counts["labels"] += 1

        requested_reviewers = pull.get("requested_reviewers") or []
        for reviewer in requested_reviewers:
            if not isinstance(reviewer, dict) or not reviewer.get("login"):
                continue
            request_event = record_observed_event(
                db,
                source="github",
                event_type="pr_review_request",
                subject_external_id=f"pull:{pr.upstream_pr_number}:reviewer:{reviewer['login']}",
                raw_payload={
                    "html_url": pull.get("html_url") or pr.upstream_url,
                    "reviewer_login": reviewer["login"],
                    "updated_at": pull.get("updated_at"),
                },
                occurred_at=_parse_timestamp(pull.get("updated_at")),
                repo_id=repo.id,
                issue_id=pr.issue_id,
                pr_id=pr.id,
            )
            label_observed_event(db, request_event)
            counts["events"] += 1
            counts["labels"] += 1

        seen_comment_subjects: set[str] = set()
        for comment in review_comments:
            raw_id = comment.get("id")
            if raw_id is None:
                continue
            login = (_comment_login(comment) or "").lower()
            if login and login in our_logins:
                continue
            subject = f"pull-comment:{raw_id}"
            seen_comment_subjects.add(subject)
            body = str(comment.get("body") or "")
            event = record_observed_event(
                db,
                source="github",
                event_type="pr_comment",
                subject_external_id=subject,
                raw_payload={
                    "github_id": str(raw_id),
                    "html_url": comment.get("html_url"),
                    "body_excerpt": _excerpt(body),
                    "created_at": comment.get("created_at"),
                    "updated_at": comment.get("updated_at"),
                    "author_association": comment.get("author_association"),
                    "user": comment.get("user") if isinstance(comment.get("user"), dict) else {},
                    "mentions_us": mentions_login(body, our_logins),
                },
                occurred_at=_parse_timestamp(comment.get("updated_at") or comment.get("created_at")),
                repo_id=repo.id,
                issue_id=pr.issue_id,
                pr_id=pr.id,
            )
            label_observed_event(db, event)
            counts["events"] += 1
            counts["labels"] += 1
        _mark_missing_subjects(
            db,
            repo_id=repo.id,
            event_type="pr_comment",
            seen_subjects=seen_comment_subjects,
            pr_id=pr.id,
        )

        seen_review_subjects: set[str] = set()
        for review in reviews:
            raw_id = review.get("id")
            if raw_id is None:
                continue
            subject = f"pull-review:{raw_id}"
            seen_review_subjects.add(subject)
            event = record_observed_event(
                db,
                source="github",
                event_type="pr_review",
                subject_external_id=subject,
                raw_payload={
                    "github_id": str(raw_id),
                    "html_url": review.get("html_url") or pull.get("html_url") or pr.upstream_url,
                    "state": review.get("state"),
                    "body_excerpt": _excerpt(review.get("body")),
                    "submitted_at": review.get("submitted_at"),
                    "user": review.get("user") if isinstance(review.get("user"), dict) else {},
                },
                occurred_at=_parse_timestamp(review.get("submitted_at")),
                repo_id=repo.id,
                issue_id=pr.issue_id,
                pr_id=pr.id,
            )
            label_observed_event(db, event)
            counts["events"] += 1
            counts["labels"] += 1
        _mark_missing_subjects(
            db,
            repo_id=repo.id,
            event_type="pr_review",
            seen_subjects=seen_review_subjects,
            pr_id=pr.id,
        )
        db.commit()  # same short-write-lock rule as the issue loop

    workflow_runs: list[dict[str, Any]] = []
    if only_pr_id is None:  # repo-wide CI is not part of a single-PR refresh
        try:
            workflow_runs = github.list_workflow_runs(full_name, count=100)
        except GitHubError as exc:
            counts["failed"] += 1
            _log.warning("outcome observation failed for %s CI: %s", full_name, exc.code)
            workflow_runs = []
    seen_ci_subjects: set[str] = set()
    for position, run in enumerate(workflow_runs):
        raw_id = run.get("id") or run.get("run_number") or canonical_hash(run)[:16]
        subject = f"ci-run:{raw_id}"
        seen_ci_subjects.add(subject)
        event = record_observed_event(
            db,
            source="github",
            event_type="ci_run",
            subject_external_id=subject,
            raw_payload={
                "github_id": str(raw_id),
                "html_url": run.get("html_url"),
                "name": run.get("name"),
                "conclusion": run.get("conclusion"),
                "status": run.get("status"),
                "updated_at": run.get("updated_at"),
                "position": position,
            },
            occurred_at=_parse_timestamp(run.get("updated_at") or run.get("created_at")),
            repo_id=repo.id,
        )
        label_observed_event(db, event)
        counts["events"] += 1
        counts["labels"] += 1
    if only_pr_id is None:
        # A single-PR refresh sees no CI list, so it must not retire CI facts.
        _mark_missing_subjects(
            db,
            repo_id=repo.id,
            event_type="ci_run",
            seen_subjects=seen_ci_subjects,
        )
        for key, value in _observe_our_comment_health(db, repo=repo, github=github).items():
            counts[key] = counts.get(key, 0) + value
    return counts


def _observe_our_comment_health(
    db: Session,
    *,
    repo: Repository,
    github: GitHubClient,
    limit: int = 60,
    within_days: int = 7,
) -> dict[str, int]:
    """Detect comments of ours that were deleted or hidden as spam (gap G3).

    A maintainer removing our comment is the strongest negative signal there
    is, and until now nothing looked for it. Bounded per sweep so the REST
    quota stays proportional to recent activity.
    """
    from app.db.models import ActionProposal, PublicAction

    counts = {"events": 0, "labels": 0, "failed": 0, "comments_removed": 0}
    cutoff = _utcnow() - timedelta(days=within_days)
    full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
    rows = (
        db.query(PublicAction)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            ActionProposal.repo_id == repo.id,
            PublicAction.status == "succeeded",
            PublicAction.action_type.in_(("ask_one_question", "reply_to_review")),
            PublicAction.executed_at >= cutoff,
        )
        .order_by(PublicAction.executed_at.desc())
        .limit(limit)
        .all()
    )
    for action in rows:
        comment_id = action.github_resource_id
        if not comment_id:
            continue
        subject = f"our-comment-removed:{comment_id}"
        already = (
            db.query(ObservedEvent)
            .filter(
                ObservedEvent.repo_id == repo.id,
                ObservedEvent.subject_external_id == subject,
            )
            .first()
        )
        if already is not None:
            continue
        try:
            github.get_issue_comment(full_name, int(comment_id))
            continue  # still live
        except (TypeError, ValueError):
            continue
        except GitHubError as exc:
            if exc.code != "repo_not_found":  # 404 == deleted or hidden
                counts["failed"] += 1
                continue
        proposal = db.get(ActionProposal, action.proposal_id)
        event = record_observed_event(
            db,
            source="github",
            event_type="our_comment_removed",
            subject_external_id=subject,
            raw_payload={
                "github_id": str(comment_id),
                "html_url": action.github_url,
                "posted_at": action.executed_at.isoformat() if action.executed_at else None,
            },
            occurred_at=_utcnow(),
            repo_id=repo.id,
            issue_id=proposal.issue_id if proposal else None,
        )
        label_observed_event(db, event)
        counts["events"] += 1
        counts["labels"] += 1
        counts["comments_removed"] += 1
        _log.warning("our comment was removed: %s", action.github_url)
    if counts["comments_removed"]:
        db.commit()
    return counts


def _mark_missing_subjects(
    db: Session,
    *,
    repo_id: int,
    event_type: str,
    seen_subjects: set[str],
    issue_id: int | None = None,
    pr_id: int | None = None,
) -> None:
    query = db.query(ObservedEvent).filter(
        ObservedEvent.repo_id == repo_id,
        ObservedEvent.event_type == event_type,
        ObservedEvent.is_current.is_(True),
    )
    if issue_id is not None:
        query = query.filter(ObservedEvent.issue_id == issue_id)
    if pr_id is not None:
        query = query.filter(ObservedEvent.pr_id == pr_id)
    for row in query.all():
        if row.subject_external_id not in seen_subjects:
            row.is_current = False
            row.last_seen_at = _utcnow()


def sync_outcome_observer_sync(*, user_id: int | None = None) -> dict[str, int]:
    """Refresh every locally tracked repository using read-only GitHub calls."""

    db = session_scope()
    try:
        totals = {"repos": 0, "events": 0, "labels": 0, "failed": 0, "tasks_pending": 0, "tasks_escalated": 0}
        # Observation is entirely GitHub reads. With the credential rejected
        # every call fails, but the sweep still walks every tracked issue and
        # pull request of every repository, logging a failure for each — dozens
        # a minute, saturating the worker so that real runs time out at their
        # 30s stage budget (six engagement runs died that way at 04:12 on
        # 2026-08-13). Nothing is lost by waiting: GitHub truth is still there
        # when access returns, and the sweep re-reads it from scratch.
        from app.services.github_health import credential_known_bad

        if credential_known_bad(db):
            _log.info("outcome observer idle: GitHub is not accepting our credential")
            return totals
        users = {user.id: user for user in db.query(User).all()}
        clients: dict[int, GitHubClient] = {}
        repo_query = db.query(Repository)
        if user_id is not None:
            repo_query = repo_query.filter(Repository.user_id == user_id)
        for repo in repo_query.all():
            user = users.get(repo.user_id)
            if user is None:
                totals["failed"] += 1
                continue
            github = clients.setdefault(user.id, GitHubClient.for_user(user))
            result = observe_repository_outcomes(db, repo=repo, user=user, github=github)
            db.commit()
            totals["repos"] += 1
            for key in ("events", "labels", "failed"):
                totals[key] += result[key]
        task_counts = reconcile_follow_through_tasks(db)
        db.commit()
        totals["tasks_pending"] = task_counts["pending"]
        totals["tasks_escalated"] = task_counts["escalated"]
        _log.info("outcome observer sync: %s", totals)
        return totals
    finally:
        db.close()


async def sync_outcome_observer(ctx: dict[str, Any]) -> dict[str, int]:
    """ARQ entry point for read-only outcome observation."""
    from app.pipeline.queue import offload

    return await offload(sync_outcome_observer_sync)


def build_outcome_dashboard(db: Session, *, user_id: int, days: int = 30) -> dict[str, Any]:
    """Return source-linked M4 outcomes without converting activity into success."""

    results = build_results_dashboard(db, user_id=user_id, days=days)
    repo_ids = [row[0] for row in db.query(Repository.id).filter(Repository.user_id == user_id).all()]
    if not repo_ids:
        return {
            "window_days": days,
            "generated_at": _utcnow().isoformat(),
            "existing_results": results,
            "observation": {
                "current_facts": 0,
                "ci_passed": 0,
                "ci_failed": 0,
                "review_requests": 0,
                "reviews_approved": 0,
                "changes_requested": 0,
                "labels": {},
            },
            "follow_through": {"pending": 0, "escalated": 0, "fulfilled": 0, "items": []},
            "recent_facts": [],
        }

    events = (
        db.query(ObservedEvent)
        .filter(ObservedEvent.repo_id.in_(repo_ids), ObservedEvent.is_current.is_(True))
        .order_by(ObservedEvent.occurred_at.desc(), ObservedEvent.id.desc())
        .all()
    )
    labels = (
        db.query(OutcomeLabel)
        .join(ObservedEvent, ObservedEvent.id == OutcomeLabel.observed_event_id)
        .filter(
            ObservedEvent.repo_id.in_(repo_ids),
            ObservedEvent.is_current.is_(True),
            OutcomeLabel.taxonomy_version == TAXONOMY_VERSION,
            OutcomeLabel.classifier_version == OBSERVER_VERSION,
        )
        .all()
    )
    labels_by_event = {label.observed_event_id: label for label in labels}
    label_counts: dict[str, int] = {}
    for label in labels:
        label_counts[label.label] = label_counts.get(label.label, 0) + 1

    tasks = (
        db.query(FollowThroughTask)
        .filter(FollowThroughTask.repo_id.in_(repo_ids))
        .order_by(FollowThroughTask.due_at.asc(), FollowThroughTask.id.asc())
        .all()
    )
    task_rows = []
    task_counts = {"pending": 0, "escalated": 0, "fulfilled": 0}
    for task in tasks:
        task_counts[task.status] = task_counts.get(task.status, 0) + 1
        source = db.get(ObservedEvent, task.source_event_id)
        payload = source.raw_payload_redacted if source is not None else {}
        task_rows.append(
            {
                "id": task.id,
                "status": task.status,
                "action_type": task.action_type,
                "due_at": task.due_at.isoformat(),
                "repo_id": task.repo_id,
                "issue_id": task.issue_id,
                "pr_id": task.pr_id,
                "reason_codes": task.reason_codes,
                "evidence_url": payload.get("html_url"),
                "source_event_id": task.source_event_id,
            }
        )
    recent = []
    for event in events[:50]:
        label = labels_by_event.get(event.id)
        payload = event.raw_payload_redacted or {}
        recent.append(
            {
                "id": event.id,
                "event_type": event.event_type,
                "label": label.label if label else "unclassified",
                "action_required": label.action_required if label else "none",
                "repo_id": event.repo_id,
                "issue_id": event.issue_id,
                "pr_id": event.pr_id,
                "occurred_at": event.occurred_at.isoformat(),
                "evidence_url": payload.get("html_url"),
                "actor": _comment_login(payload),
                "summary": payload.get("body_excerpt") or payload.get("name") or payload.get("state"),
            }
        )
    return {
        "window_days": days,
        "generated_at": _utcnow().isoformat(),
        "existing_results": results,
        "observation": {
            "current_facts": len(events),
            "ci_passed": label_counts.get("ci_passed", 0),
            "ci_failed": label_counts.get("ci_failed", 0),
            "review_requests": label_counts.get("review_requested", 0),
            "reviews_approved": label_counts.get("pr_approved", 0),
            "changes_requested": label_counts.get("changes_requested", 0),
            "labels": label_counts,
        },
        "follow_through": {**task_counts, "items": task_rows[:30]},
        "recent_facts": recent,
    }
