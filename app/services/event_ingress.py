"""Architecture layer ①: turn GitHub notifications into actionable signals.

Webhooks are impossible on repositories we do not own, so the authenticated
user's notification feed is the trigger surface: an @-mention or a reply on a
thread we touched shows up there within minutes.  Each notification is matched
back to a tracked issue and handed to the existing engagement poller, which
snapshots the thread and classifies the reply (layer ③).

Priority rule from the architecture: maintainer replies jump the queue, so
mentions are processed before generic subscriptions.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Issue, PullRequest, Repository, SettingKV, User
from app.services.github_client import GitHubClient, GitHubError
from app.utils.logging import get_logger

_log = get_logger(__name__)

INGRESS_CURSOR_KEY = "event_ingress:last_polled_at"
_PRIORITY_REASONS = ("mention", "author", "assign", "review_requested", "team_mention")
_ISSUE_URL = re.compile(r"/repos/([^/]+)/([^/]+)/(issues|pulls)/(\d+)")


def _cursor(db: Session) -> str | None:
    row = db.query(SettingKV).filter(SettingKV.key == INGRESS_CURSOR_KEY).first()
    if row and isinstance(row.value, dict):
        value = row.value.get("v")
        return value if isinstance(value, str) else None
    return None


def _store_cursor(db: Session, value: str) -> None:
    row = db.query(SettingKV).filter(SettingKV.key == INGRESS_CURSOR_KEY).first()
    if row:
        row.value = {"v": value}
    else:
        db.add(SettingKV(key=INGRESS_CURSOR_KEY, value={"v": value}))


def _match_target(
    db: Session, subject_url: str | None
) -> tuple[str, Issue] | tuple[str, PullRequest] | None:
    """Resolve a notification subject to a tracked issue or pull request.

    A reply or review on one of *our* pull requests arrives with a ``/pulls/``
    subject; matching only issues meant every PR conversation was discarded as
    untracked (feedback-loop gap G2).
    """
    if not subject_url:
        return None
    m = _ISSUE_URL.search(subject_url)
    if not m:
        return None
    owner, name, kind, number = m.group(1), m.group(2), m.group(3), int(m.group(4))
    if kind == "pulls":
        pr = (
            db.query(PullRequest)
            .join(Repository, Repository.id == PullRequest.repo_id)
            .filter(
                Repository.upstream_owner == owner,
                Repository.upstream_name == name,
                PullRequest.upstream_pr_number == number,
            )
            .first()
        )
        return ("pr", pr) if pr is not None else None
    issue = (
        db.query(Issue)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(
            Repository.upstream_owner == owner,
            Repository.upstream_name == name,
            Issue.github_number == number,
        )
        .first()
    )
    return ("issue", issue) if issue is not None else None


def _sort_key(notification: dict[str, Any]) -> tuple[int, str]:
    reason = str(notification.get("reason") or "")
    priority = 0 if reason in _PRIORITY_REASONS else 1
    return (priority, str(notification.get("updated_at") or ""))


def poll_event_ingress(db: Session, *, client: GitHubClient, limit: int = 50) -> dict[str, Any]:
    """Fetch notifications and refresh engagement state for matched issues.

    Returns a summary; each matched issue is re-polled through the existing
    engagement poller so reply classification and follow-through creation stay
    on their single code path.
    """
    from app.services import issue_preflight
    from app.services.engagement_poller import poll_one_issue
    from app.services.outcome_observer import observe_repository_outcomes

    since = _cursor(db) or (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        notifications = client.list_notifications(since=since, per_page=limit)
    except GitHubError as exc:
        _log.warning("event ingress fetch failed: %s", exc.code)
        return {"fetched": 0, "matched": 0, "processed": 0, "error": exc.code}

    matched = 0
    processed = 0
    unmatched: list[str] = []
    our_logins = issue_preflight.user_logins(db, client)

    for note in sorted(notifications, key=_sort_key):
        subject = note.get("subject") or {}
        target = _match_target(db, subject.get("url"))
        if target is None:
            title = str(subject.get("title") or "")[:60]
            if title:
                unmatched.append(title)
            continue
        matched += 1
        kind, row = target
        try:
            if kind == "issue":
                poll_one_issue(db, row, client, our_logins)
            else:
                repo = db.get(Repository, row.repo_id)
                owner = db.get(User, repo.user_id) if repo else None
                if repo is None or owner is None:
                    continue
                # Same observation path as the hourly sweep, narrowed to this
                # PR so a review is recorded within one ingress cycle.
                observe_repository_outcomes(
                    db, repo=repo, user=owner, github=client, only_pr_id=row.id
                )
            processed += 1
        except GitHubError as exc:
            _log.warning("ingress poll failed %s=%s err=%s", kind, row.id, exc.code)

    newest = max((str(n.get("updated_at") or "") for n in notifications), default="")
    if newest:
        _store_cursor(db, newest)
    db.flush()
    result = {
        "fetched": len(notifications),
        "matched": matched,
        "processed": processed,
        "untracked": len(unmatched),
        "since": since,
    }
    _log.info("event_ingress_polled", extra=result)
    return result


def poll_event_ingress_sync() -> dict[str, Any]:
    """Session-managing entry point for the worker cron."""
    from app.db.session import session_scope

    db = session_scope()
    try:
        user = db.query(User).first()
        if user is None:
            return {"fetched": 0, "matched": 0, "processed": 0}
        client = GitHubClient.for_user(user)
        result = poll_event_ingress(db, client=client)
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        _log.warning("event ingress sweep failed: %s", exc)
        return {"fetched": 0, "matched": 0, "processed": 0, "error": type(exc).__name__}
    finally:
        db.close()


async def poll_event_ingress_job(ctx: dict[str, Any]) -> dict[str, Any]:
    """ARQ entry point."""
    from app.pipeline.queue import offload

    return await offload(poll_event_ingress_sync)
