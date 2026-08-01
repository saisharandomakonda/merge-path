"""Persist and aggregate real GitHub outcomes from first-contact comments."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    Issue,
    IssueComment,
    IssueEngagementReply,
    IssueEngagementSnapshot,
    PullRequest,
    Repository,
    User,
)
from app.db.session import session_scope
from app.services.github_client import GitHubClient, GitHubError
from app.services.reply_signals import (
    CLASSIFIER_VERSION,
    GOOD_SIGNALS,
    NEGATIVE_SIGNALS,
    classify_reply,
    mentions_login,
)
from app.utils.logging import get_logger

_log = get_logger(__name__)

MAINTAINER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_BOT_LOGINS = frozenset({"dependabot", "github-actions", "renovate", "codecov"})


@dataclass(frozen=True)
class ClassifiedReply:
    github_comment_id: int | None
    github_url: str | None
    author_login: str | None
    author_association: str
    responder_kind: str
    body_excerpt: str | None
    created_at: datetime | None
    mentions_us: bool
    signal: str
    signal_reason: str
    action_required: str
    is_good_signal: bool
    is_negative_signal: bool


@dataclass(frozen=True)
class EngagementSummary:
    external_reply_count: int
    human_reply_count: int
    maintainer_reply_count: int
    contributor_reply_count: int
    bot_reply_count: int
    maintainer_logins: tuple[str, ...]
    contributor_logins: tuple[str, ...]
    bot_logins: tuple[str, ...]
    mention_count: int
    mentioner_logins: tuple[str, ...]
    good_signal_count: int
    negative_signal_count: int
    action_required_count: int
    first_human_reply_at: datetime | None
    first_maintainer_reply_at: datetime | None
    latest_reply_at: datetime | None
    latest_reply_url: str | None
    latest_reply_author: str | None
    latest_reply_association: str | None
    latest_reply_kind: str | None
    latest_reply_excerpt: str | None
    latest_signal: str | None
    latest_signal_reason: str | None
    latest_action_required: str | None
    replies: tuple[ClassifiedReply, ...]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        return _aware(parsed)
    except ValueError:
        return None


def _comment_login(comment: dict[str, Any]) -> str | None:
    user = comment.get("user")
    if not isinstance(user, dict):
        user = {}
    raw = user.get("login") or comment.get("author_login")
    login = str(raw).strip() if raw else ""
    return login or None


def _is_bot(comment: dict[str, Any], login: str | None) -> bool:
    user = comment.get("user")
    user_type = str(user.get("type") or "") if isinstance(user, dict) else ""
    if user_type.lower() == "bot":
        return True
    if not login:
        return False
    normalized = login.lower()
    return normalized.endswith("[bot]") or normalized in _BOT_LOGINS


def _excerpt(body: Any) -> str | None:
    if not isinstance(body, str):
        return None
    collapsed = re.sub(r"\s+", " ", body).strip()
    if not collapsed:
        return None
    return collapsed if len(collapsed) <= 800 else collapsed[:797] + "..."


def summarize_external_replies(
    *,
    first_contact_at: datetime,
    comments: list[dict[str, Any]],
    our_comment_ids: set[int],
    our_logins: set[str],
) -> EngagementSummary:
    """Classify comments posted after our first contact without double-counting us."""
    first_at = _aware(first_contact_at) or _utcnow()
    normalized_logins = {login.lower() for login in our_logins if login}
    maintainers: set[str] = set()
    contributors: set[str] = set()
    bots: set[str] = set()
    human_count = 0
    maintainer_count = 0
    contributor_count = 0
    bot_count = 0
    mentioners: set[str] = set()
    replies: list[ClassifiedReply] = []
    latest: tuple[datetime, dict[str, Any], str | None, str, str, Any] | None = None
    first_human_reply_at: datetime | None = None
    first_maintainer_reply_at: datetime | None = None

    for comment in comments:
        raw_id = comment.get("id")
        try:
            comment_id = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            comment_id = None
        if comment_id is not None and comment_id in our_comment_ids:
            continue

        login = _comment_login(comment)
        if login and login.lower() in normalized_logins:
            continue

        created_at = _parse_iso(comment.get("created_at"))
        if created_at is not None and created_at <= first_at:
            continue

        association = str(comment.get("author_association") or "NONE").upper()
        if _is_bot(comment, login):
            kind = "bot"
            bot_count += 1
            if login:
                bots.add(login)
        elif association in MAINTAINER_ASSOCIATIONS:
            kind = "maintainer"
            human_count += 1
            maintainer_count += 1
            if login:
                maintainers.add(login)
        else:
            kind = "contributor"
            human_count += 1
            contributor_count += 1
            if login:
                contributors.add(login)

        mentioned = mentions_login(str(comment.get("body") or ""), normalized_logins)
        if mentioned and login:
            mentioners.add(login)
        classified = classify_reply(
            str(comment.get("body") or ""),
            association,
            kind,
            mentions_us=mentioned,
        )
        reply = ClassifiedReply(
            github_comment_id=comment_id,
            github_url=str(comment.get("html_url") or "") or None,
            author_login=login,
            author_association=association,
            responder_kind=kind,
            body_excerpt=_excerpt(comment.get("body")),
            created_at=created_at,
            mentions_us=mentioned,
            signal=classified.signal,
            signal_reason=classified.reason,
            action_required=classified.action_required,
            is_good_signal=classified.is_good_signal,
            is_negative_signal=classified.is_negative_signal,
        )
        replies.append(reply)

        if kind != "bot" and created_at is not None:
            if first_human_reply_at is None or created_at < first_human_reply_at:
                first_human_reply_at = created_at
        if kind == "maintainer" and created_at is not None:
            if first_maintainer_reply_at is None or created_at < first_maintainer_reply_at:
                first_maintainer_reply_at = created_at

        comparable_at = created_at or first_at
        if latest is None or comparable_at >= latest[0]:
            latest = (comparable_at, comment, login, association, kind, classified)

    latest_comment = latest[1] if latest else {}
    return EngagementSummary(
        external_reply_count=human_count + bot_count,
        human_reply_count=human_count,
        maintainer_reply_count=maintainer_count,
        contributor_reply_count=contributor_count,
        bot_reply_count=bot_count,
        maintainer_logins=tuple(sorted(maintainers, key=str.lower)),
        contributor_logins=tuple(sorted(contributors, key=str.lower)),
        bot_logins=tuple(sorted(bots, key=str.lower)),
        mention_count=sum(1 for reply in replies if reply.mentions_us),
        mentioner_logins=tuple(sorted(mentioners, key=str.lower)),
        good_signal_count=sum(1 for reply in replies if reply.is_good_signal),
        negative_signal_count=sum(1 for reply in replies if reply.is_negative_signal),
        action_required_count=sum(1 for reply in replies if reply.action_required != "none"),
        first_human_reply_at=first_human_reply_at,
        first_maintainer_reply_at=first_maintainer_reply_at,
        latest_reply_at=latest[0] if latest else None,
        latest_reply_url=str(latest_comment.get("html_url") or "") or None,
        latest_reply_author=latest[2] if latest else None,
        latest_reply_association=latest[3] if latest else None,
        latest_reply_kind=latest[4] if latest else None,
        latest_reply_excerpt=_excerpt(latest_comment.get("body")) if latest else None,
        latest_signal=latest[5].signal if latest else None,
        latest_signal_reason=latest[5].reason if latest else None,
        latest_action_required=latest[5].action_required if latest else None,
        replies=tuple(replies),
    )


def record_engagement_snapshot(
    db: Session,
    *,
    issue: Issue,
    first_contact: IssueComment,
    comments: list[dict[str, Any]],
    our_comment_ids: set[int],
    our_logins: set[str],
) -> IssueEngagementSnapshot:
    """Upsert one issue's externally visible engagement result."""
    first_contact_at = _aware(first_contact.posted_at or first_contact.created_at) or _utcnow()
    summary = summarize_external_replies(
        first_contact_at=first_contact_at,
        comments=comments,
        our_comment_ids=our_comment_ids,
        our_logins=our_logins,
    )
    snapshot = (
        db.query(IssueEngagementSnapshot)
        .filter(IssueEngagementSnapshot.issue_id == issue.id)
        .first()
    )
    if snapshot is None:
        snapshot = IssueEngagementSnapshot(issue_id=issue.id, first_contact_at=first_contact_at)
        db.add(snapshot)

    snapshot.first_contact_at = first_contact_at
    snapshot.external_reply_count = summary.external_reply_count
    snapshot.human_reply_count = summary.human_reply_count
    snapshot.maintainer_reply_count = summary.maintainer_reply_count
    snapshot.contributor_reply_count = summary.contributor_reply_count
    snapshot.bot_reply_count = summary.bot_reply_count
    snapshot.maintainer_logins = list(summary.maintainer_logins)
    snapshot.contributor_logins = list(summary.contributor_logins)
    snapshot.bot_logins = list(summary.bot_logins)
    snapshot.mention_count = summary.mention_count
    snapshot.mentioner_logins = list(summary.mentioner_logins)
    snapshot.good_signal_count = summary.good_signal_count
    snapshot.negative_signal_count = summary.negative_signal_count
    snapshot.action_required_count = summary.action_required_count
    snapshot.first_human_reply_at = summary.first_human_reply_at
    snapshot.first_maintainer_reply_at = summary.first_maintainer_reply_at
    snapshot.latest_reply_at = summary.latest_reply_at
    snapshot.latest_reply_url = summary.latest_reply_url
    snapshot.latest_reply_author = summary.latest_reply_author
    snapshot.latest_reply_association = summary.latest_reply_association
    snapshot.latest_reply_kind = summary.latest_reply_kind
    snapshot.latest_reply_excerpt = summary.latest_reply_excerpt
    snapshot.latest_signal = summary.latest_signal
    snapshot.latest_signal_reason = summary.latest_signal_reason
    snapshot.latest_action_required = summary.latest_action_required
    snapshot.synced_at = _utcnow()

    existing_replies = {
        row.github_comment_id: row
        for row in db.query(IssueEngagementReply)
        .filter(IssueEngagementReply.issue_id == issue.id)
        .all()
    }
    for row in existing_replies.values():
        row.is_current = False
        row.last_seen_at = _utcnow()
    for reply in summary.replies:
        if reply.github_comment_id is None:
            continue
        reply_row = existing_replies.get(reply.github_comment_id)
        if reply_row is None:
            reply_row = IssueEngagementReply(
                issue_id=issue.id,
                github_comment_id=reply.github_comment_id,
                classifier_version=CLASSIFIER_VERSION,
                responder_kind=reply.responder_kind,
                signal=reply.signal,
            )
            db.add(reply_row)
        reply_row.github_url = reply.github_url
        reply_row.author_login = reply.author_login
        reply_row.author_association = reply.author_association
        reply_row.responder_kind = reply.responder_kind
        reply_row.body_excerpt = reply.body_excerpt
        reply_row.github_created_at = reply.created_at
        reply_row.mentions_us = reply.mentions_us
        reply_row.signal = reply.signal
        reply_row.signal_reason = reply.signal_reason
        reply_row.action_required = reply.action_required
        reply_row.classifier_version = CLASSIFIER_VERSION
        reply_row.is_current = True
        reply_row.last_seen_at = _utcnow()
    db.flush()
    return snapshot


def _first_contacts_for_user(
    db: Session,
    user_id: int,
) -> dict[int, tuple[IssueComment, Issue, Repository]]:
    rows = (
        db.query(IssueComment, Issue, Repository)
        .join(Issue, Issue.id == IssueComment.issue_id)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(
            Repository.user_id == user_id,
            IssueComment.kind == "first_contact",
            IssueComment.status == "posted",
        )
        .order_by(IssueComment.id.asc())
        .all()
    )
    first_by_issue: dict[int, tuple[IssueComment, Issue, Repository]] = {}
    for first_contact, issue, repo in rows:
        first_by_issue.setdefault(issue.id, (first_contact, issue, repo))
    return first_by_issue


def sync_engagement_results_sync(batch_size: int | None = None) -> dict[str, int]:
    """Refresh an oldest-first bounded batch of first-contact outcomes from GitHub."""
    db = session_scope()
    try:
        users = {user.id: user for user in db.query(User).all()}
        first_by_issue: dict[int, tuple[IssueComment, Issue, Repository]] = {}
        for user_id in users:
            first_by_issue.update(_first_contacts_for_user(db, user_id))
        if not first_by_issue:
            return {"total": 0, "selected": 0, "synced": 0, "failed": 0}

        snapshots = {
            row.issue_id: row for row in db.query(IssueEngagementSnapshot).all()
        }
        ordered = sorted(
            first_by_issue.values(),
            key=lambda row: (
                row[1].id in snapshots,
                _aware(snapshots[row[1].id].synced_at)
                if row[1].id in snapshots
                else datetime.min.replace(tzinfo=UTC),
                row[0].id,
            ),
        )
        limit = max(1, batch_size or settings.results_sync_batch_size)
        selected = ordered[:limit]
        clients: dict[int, GitHubClient] = {}
        our_logins = {
            user.github_username.lower()
            for user in users.values()
            if user.github_username
        }
        checked_ids = [row[1].id for row in selected]
        our_ids_by_issue: dict[int, set[int]] = {issue_id: set() for issue_id in checked_ids}
        if checked_ids:
            for issue_id, comment_id in (
                db.query(IssueComment.issue_id, IssueComment.github_comment_id)
                .filter(
                    IssueComment.issue_id.in_(checked_ids),
                    IssueComment.github_comment_id.isnot(None),
                )
                .all()
            ):
                our_ids_by_issue[issue_id].add(comment_id)

        synced = 0
        failed = 0
        for first_contact, issue, repo in selected:
            user = users.get(repo.user_id)
            if user is None:
                failed += 1
                continue
            gh = clients.get(user.id)
            if gh is None:
                gh = GitHubClient.for_user(user)
                clients[user.id] = gh
            full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
            try:
                comments = gh.list_issue_comments(full_name, issue.github_number)
                record_engagement_snapshot(
                    db,
                    issue=issue,
                    first_contact=first_contact,
                    comments=comments,
                    our_comment_ids=our_ids_by_issue.get(issue.id, set()),
                    our_logins=our_logins,
                )
                db.commit()
                synced += 1
            except GitHubError as exc:
                failed += 1
                _log.warning("result sync failed for %s#%s: %s", full_name, issue.github_number, exc.code)
            except Exception as exc:  # pragma: no cover - defensive per-item isolation
                db.rollback()
                failed += 1
                _log.warning("result sync failed for issue %s: %s", issue.id, exc)

        result = {
            "total": len(first_by_issue),
            "selected": len(selected),
            "synced": synced,
            "failed": failed,
        }
        _log.info("engagement results sync: %s", result)
        return result
    finally:
        db.close()


async def sync_engagement_results(ctx: dict[str, Any]) -> dict[str, int]:
    from app.pipeline.queue import offload

    return await offload(sync_engagement_results_sync)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware else None


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def build_results_dashboard(db: Session, *, user_id: int, days: int = 30) -> dict[str, Any]:
    """Return result-only metrics for first contacts in the selected window."""
    cutoff = _utcnow() - timedelta(days=days) if days > 0 else None
    comment_rows = (
        db.query(IssueComment, Issue, Repository)
        .join(Issue, Issue.id == IssueComment.issue_id)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(Repository.user_id == user_id, IssueComment.status == "posted")
        .order_by(IssueComment.id.asc())
        .all()
    )

    posted_rows: list[tuple[IssueComment, Issue, Repository]] = []
    first_by_issue: dict[int, tuple[IssueComment, Issue, Repository]] = {}
    for comment, issue, repo in comment_rows:
        happened_at = _aware(comment.posted_at or comment.created_at)
        if cutoff is not None and (happened_at is None or happened_at < cutoff):
            continue
        posted_rows.append((comment, issue, repo))
        if comment.kind == "first_contact":
            first_by_issue.setdefault(issue.id, (comment, issue, repo))

    issue_ids = list(first_by_issue)
    snapshots = {
        row.issue_id: row
        for row in (
            db.query(IssueEngagementSnapshot)
            .filter(IssueEngagementSnapshot.issue_id.in_(issue_ids))
            .all()
            if issue_ids
            else []
        )
    }
    synced = [snapshots[issue_id] for issue_id in issue_ids if issue_id in snapshots]
    replies_by_issue: dict[int, list[IssueEngagementReply]] = {issue_id: [] for issue_id in issue_ids}
    if issue_ids:
        for reply in (
            db.query(IssueEngagementReply)
            .filter(
                IssueEngagementReply.issue_id.in_(issue_ids),
                IssueEngagementReply.is_current.is_(True),
            )
            .all()
        ):
            replies_by_issue[reply.issue_id].append(reply)

    repo_ids = sorted({repo.id for _first, _issue, repo in first_by_issue.values()})
    prs = (
        db.query(PullRequest).filter(PullRequest.repo_id.in_(repo_ids)).all()
        if repo_ids
        else []
    )
    prs_by_repo: dict[int, list[PullRequest]] = {repo_id: [] for repo_id in repo_ids}
    for pr in prs:
        prs_by_repo.setdefault(pr.repo_id, []).append(pr)

    conversations = sum(1 for row in synced if row.external_reply_count > 0)
    human_conversations = sum(1 for row in synced if row.human_reply_count > 0)
    maintainer_conversations = sum(1 for row in synced if row.maintainer_reply_count > 0)
    bot_only = sum(
        1 for row in synced if row.bot_reply_count > 0 and row.human_reply_count == 0
    )
    maintainers = {
        login for row in synced for login in (row.maintainer_logins or []) if login
    }
    contributors = {
        login for row in synced for login in (row.contributor_logins or []) if login
    }
    bots = {login for row in synced for login in (row.bot_logins or []) if login}
    humans = maintainers | contributors
    mentioners = {
        login for row in synced for login in (row.mentioner_logins or []) if login
    }

    outcomes = {
        "explicit_go_ahead": 0,
        "positive_feedback": 0,
        "needs_review": 0,
        "stop_signal": 0,
        "neutral_maintainer": 0,
        "contributor_only": 0,
        "bot_only": 0,
        "awaiting": 0,
        "stale": 0,
        "unsynced": 0,
    }
    outcome_by_issue: dict[int, str] = {}
    for issue_id, (_first, issue, _repo) in first_by_issue.items():
        snapshot = snapshots.get(issue_id)
        reply_rows = replies_by_issue.get(issue_id, [])
        signals = {row.signal for row in reply_rows}
        actions = {row.action_required for row in reply_rows}
        if snapshot is None:
            outcome = "unsynced"
        elif signals & NEGATIVE_SIGNALS or snapshot.negative_signal_count > 0:
            outcome = "stop_signal"
        elif "explicit_go_ahead" in signals or snapshot.latest_signal == "explicit_go_ahead":
            outcome = "explicit_go_ahead"
        elif actions & {"review_reply", "pause_repo"} or snapshot.latest_action_required in {
            "review_reply",
            "pause_repo",
        }:
            outcome = "needs_review"
        elif signals & (GOOD_SIGNALS - {"explicit_go_ahead"}) or snapshot.good_signal_count > 0:
            outcome = "positive_feedback"
        elif snapshot.maintainer_reply_count > 0:
            outcome = "neutral_maintainer"
        elif snapshot.contributor_reply_count > 0:
            outcome = "contributor_only"
        elif snapshot.bot_reply_count > 0:
            outcome = "bot_only"
        elif issue.status == "stale":
            outcome = "stale"
        else:
            outcome = "awaiting"
        outcome_by_issue[issue_id] = outcome
        outcomes[outcome] += 1

    repo_stats: dict[int, dict[str, Any]] = {}
    recent: list[dict[str, Any]] = []
    for issue_id, (first_contact, issue, repo) in first_by_issue.items():
        stats = repo_stats.setdefault(
            repo.id,
            {
                "repo_id": repo.id,
                "repo_full_name": f"{repo.upstream_owner}/{repo.upstream_name}",
                "first_contacts": 0,
                "conversations": 0,
                "human_replies": 0,
                "maintainer_replies": 0,
                "contributor_replies": 0,
                "bot_replies": 0,
                "mentions": 0,
                "good_signals": 0,
                "negative_signals": 0,
                "action_required": 0,
                "maintainers": set(),
                "contributors": set(),
                "bots": set(),
                "mentioners": set(),
                "latest_reply_at": None,
            },
        )
        stats["first_contacts"] += 1
        snapshot = snapshots.get(issue_id)
        if snapshot is None:
            continue
        if snapshot.external_reply_count > 0:
            stats["conversations"] += 1
        stats["human_replies"] += snapshot.human_reply_count
        stats["maintainer_replies"] += snapshot.maintainer_reply_count
        stats["contributor_replies"] += snapshot.contributor_reply_count
        stats["bot_replies"] += snapshot.bot_reply_count
        stats["mentions"] += snapshot.mention_count
        stats["good_signals"] += snapshot.good_signal_count
        stats["negative_signals"] += snapshot.negative_signal_count
        stats["action_required"] += snapshot.action_required_count
        stats["maintainers"].update(snapshot.maintainer_logins or [])
        stats["contributors"].update(snapshot.contributor_logins or [])
        stats["bots"].update(snapshot.bot_logins or [])
        stats["mentioners"].update(snapshot.mentioner_logins or [])
        latest_at = _aware(snapshot.latest_reply_at)
        current_latest = _aware(stats["latest_reply_at"])
        if latest_at and (current_latest is None or latest_at > current_latest):
            stats["latest_reply_at"] = latest_at

        if snapshot.external_reply_count > 0:
            recent.append(
                {
                    "issue_id": issue.id,
                    "issue_number": issue.github_number,
                    "issue_title": issue.title,
                    "issue_status": issue.status,
                    "repo_id": repo.id,
                    "repo_full_name": f"{repo.upstream_owner}/{repo.upstream_name}",
                    "first_contact_url": first_contact.posted_url,
                    "first_contact_at": _iso(first_contact.posted_at or first_contact.created_at),
                    "external_replies": snapshot.external_reply_count,
                    "human_replies": snapshot.human_reply_count,
                    "maintainer_replies": snapshot.maintainer_reply_count,
                    "contributor_replies": snapshot.contributor_reply_count,
                    "bot_replies": snapshot.bot_reply_count,
                    "maintainers": snapshot.maintainer_logins or [],
                    "contributors": snapshot.contributor_logins or [],
                    "bots": snapshot.bot_logins or [],
                    "mentions": snapshot.mention_count,
                    "mentioners": snapshot.mentioner_logins or [],
                    "good_signals": snapshot.good_signal_count,
                    "negative_signals": snapshot.negative_signal_count,
                    "action_required_count": snapshot.action_required_count,
                    "outcome": outcome_by_issue.get(issue_id, "unsynced"),
                    "latest_reply_at": _iso(snapshot.latest_reply_at),
                    "latest_reply_url": snapshot.latest_reply_url,
                    "latest_reply_author": snapshot.latest_reply_author,
                    "latest_reply_kind": snapshot.latest_reply_kind,
                    "latest_reply_excerpt": snapshot.latest_reply_excerpt,
                    "latest_signal": snapshot.latest_signal,
                    "latest_signal_reason": snapshot.latest_signal_reason,
                    "latest_action_required": snapshot.latest_action_required,
                    "first_human_reply_at": _iso(snapshot.first_human_reply_at),
                    "first_maintainer_reply_at": _iso(snapshot.first_maintainer_reply_at),
                }
            )

    by_repo: list[dict[str, Any]] = []
    for stats in repo_stats.values():
        first_contacts = stats["first_contacts"]
        by_repo.append(
            {
                **{
                    key: value
                    for key, value in stats.items()
                    if key
                    not in {
                        "maintainers",
                        "contributors",
                        "bots",
                        "mentioners",
                        "latest_reply_at",
                    }
                },
                "unique_maintainers": len(stats["maintainers"]),
                "unique_contributors": len(stats["contributors"]),
                "unique_bots": len(stats["bots"]),
                "unique_mentioners": len(stats["mentioners"]),
                "engagement_rate": _rate(stats["conversations"], first_contacts),
                "good_signal_rate": _rate(stats["good_signals"], first_contacts),
                "prs_raised": len(prs_by_repo.get(stats["repo_id"], [])),
                "prs_merged": sum(
                    1 for pr in prs_by_repo.get(stats["repo_id"], []) if pr.status == "merged"
                ),
                "latest_reply_at": _iso(stats["latest_reply_at"]),
            }
        )
    by_repo.sort(
        key=lambda row: (
            row["conversations"],
            row["maintainer_replies"],
            row["human_replies"],
            row["first_contacts"],
        ),
        reverse=True,
    )
    epoch = datetime.min.replace(tzinfo=UTC)
    recent.sort(
        key=lambda row: _parse_iso(row["latest_reply_at"]) or epoch,
        reverse=True,
    )
    last_synced = max((_aware(row.synced_at) or epoch for row in synced), default=None)

    first_contacts_posted = len(first_by_issue)
    synced_count = len(synced)
    raised_in_window = 0
    merged_in_window = 0
    for pr in prs:
        opened_at = _aware(pr.opened_at)
        merged_at = _aware(pr.merged_at)
        if cutoff is None or (opened_at is not None and opened_at >= cutoff):
            raised_in_window += 1
        if pr.status == "merged" and (
            cutoff is None or (merged_at is not None and merged_at >= cutoff)
        ):
            merged_in_window += 1
    terminal_prs = sum(1 for pr in prs if pr.status in {"merged", "closed"})
    return {
        "window_days": days,
        "generated_at": _iso(_utcnow()),
        "sync": {
            "synced_first_contacts": synced_count,
            "pending_first_contacts": max(0, first_contacts_posted - synced_count),
            "last_synced_at": _iso(last_synced),
        },
        "totals": {
            "comments_posted": len(posted_rows),
            "first_contacts_posted": first_contacts_posted,
            "followups_posted": sum(1 for row in posted_rows if row[0].kind != "first_contact"),
            "conversations_started": conversations,
            "unanswered_synced": sum(1 for row in synced if row.external_reply_count == 0),
            "human_engaged_comments": human_conversations,
            "maintainer_engaged_comments": maintainer_conversations,
            "contributor_only_comments": outcomes["contributor_only"],
            "bot_only_comments": bot_only,
            "external_replies": sum(row.external_reply_count for row in synced),
            "human_replies": sum(row.human_reply_count for row in synced),
            "maintainer_replies": sum(row.maintainer_reply_count for row in synced),
            "contributor_replies": sum(row.contributor_reply_count for row in synced),
            "bot_replies": sum(row.bot_reply_count for row in synced),
            "unique_human_responders": len(humans),
            "unique_maintainers": len(maintainers),
            "unique_contributors": len(contributors),
            "unique_bots": len(bots),
            "mentions": sum(row.mention_count for row in synced),
            "unique_mentioners": len(mentioners),
            "good_signals": sum(row.good_signal_count for row in synced),
            "negative_signals": sum(row.negative_signal_count for row in synced),
            "action_required": sum(row.action_required_count for row in synced),
            "explicit_go_ahead": outcomes["explicit_go_ahead"],
            "engagement_rate": _rate(conversations, synced_count),
            "human_engagement_rate": _rate(human_conversations, synced_count),
            "maintainer_engagement_rate": _rate(maintainer_conversations, synced_count),
        },
        "outcomes": outcomes,
        "pull_requests": {
            "raised": raised_in_window,
            "open": sum(1 for pr in prs if pr.status == "open"),
            "merged": merged_in_window,
            "closed": sum(1 for pr in prs if pr.status == "closed"),
            "merge_rate": _rate(sum(1 for pr in prs if pr.status == "merged"), terminal_prs),
            "ready_for_pr": outcomes["explicit_go_ahead"],
        },
        "responders": {
            "maintainers": sorted(maintainers, key=str.lower),
            "contributors": sorted(contributors, key=str.lower),
            "bots": sorted(bots, key=str.lower),
        },
        "recent": recent[:25],
        "needs_attention": [
            row
            for row in recent
            if row["latest_action_required"] in {"open_pr", "review_reply", "pause_repo"}
            or row["negative_signals"] > 0
        ][:25],
        "bot_recent": [row for row in recent if row["bot_replies"] > 0][:25],
        "by_repo": by_repo,
    }
