"""Engagement poller — watches `commented` issues for a maintainer signal.

For each issue we've left a first-contact comment on (see
`build_docs/policies/engagement_voice.md` and `specs/02`):

  - maintainer reply (substantive) or assignment to us  → `engaged`, queue issue_fix
  - maintainer says duplicate / won't fix / out of scope → `declined`
  - someone else assigned                                → `declined` (taken)
  - silence past `engagement_response_days`             → post one nudge
  - silence past `engagement_nudge_days` after the nudge → `stale`

Runs periodically (ARQ cron) alongside the traction poller.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import settings
from app.db.models import Issue, IssueComment, PipelineRun, Repository, User
from app.db.session import session_scope
from app.pipeline.queue import enqueue_run
from app.services import issue_preflight
from app.services.github_client import GitHubClient, GitHubError
from app.utils.logging import get_logger

_log = get_logger(__name__)

_MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

_STOP_PHRASES = (
    "duplicate of",
    "wontfix",
    "won't fix",
    "wont fix",
    "out of scope",
    "not planned",
    "won't be accepted",
    "wont be accepted",
    "we don't accept",
    "we do not accept",
    "closing this as",
    "by design",
)

_NUDGE_TEXT = (
    "Any thoughts on the approach above? Happy to proceed either way — just want "
    "to make sure a PR would be welcome before I open one."
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _classify_comment(body: str | None, association: str | None) -> str | None:
    """Return 'engaged', 'declined', or None for a single new comment."""
    text = (body or "").strip()
    if len(text) < 8:
        return None
    if (association or "").upper() not in _MAINTAINER_ASSOCIATIONS:
        return None  # only maintainer voices count
    low = text.lower()
    if any(p in low for p in _STOP_PHRASES):
        return "declined"
    return "engaged"


def _our_logins(db) -> set[str]:
    out: set[str] = set()
    for (login,) in db.query(User.github_username).filter(User.github_username.isnot(None)):
        if login:
            out.add(login.lower())
    return out


def poll_one_issue(db, issue: Issue, gh: GitHubClient, our_logins: set[str]) -> str:
    """Process one `commented` issue. Returns the outcome label."""
    repo = db.query(Repository).filter(Repository.id == issue.repo_id).first()
    if not repo:
        return "no_repo"
    full = f"{repo.upstream_owner}/{repo.upstream_name}"

    first_contact = (
        db.query(IssueComment)
        .filter(
            IssueComment.issue_id == issue.id,
            IssueComment.kind == "first_contact",
            IssueComment.status == "posted",
        )
        .order_by(IssueComment.id.asc())
        .first()
    )
    if first_contact is None:
        return "no_first_contact"
    commented_at = _aware(first_contact.posted_at) or _aware(first_contact.created_at) or _utcnow()
    our_comment_ids = {
        cid
        for (cid,) in db.query(IssueComment.github_comment_id)
        .filter(IssueComment.issue_id == issue.id, IssueComment.github_comment_id.isnot(None))
    }

    # --- assignment check ---
    try:
        gh_issue = gh.get_issue(full, issue.github_number)
    except GitHubError:
        gh_issue = {}
    assignees = [
        (a.get("login") or "").lower()
        for a in (gh_issue.get("assignees") or [])
        if isinstance(a, dict)
    ]
    if assignees:
        if our_logins & set(assignees):
            return _promote_engaged(db, issue, reason="assigned_to_us")
        return _decline(db, issue, reason="assigned_to_other")

    # --- new comments since our first-contact ---
    try:
        comments = gh.list_issue_comments(full, issue.github_number)
    except GitHubError:
        comments = []
    saw_maintainer_neutral = False
    for c in comments:
        cid = c.get("id")
        if cid in our_comment_ids:
            continue
        created = _parse_iso(c.get("created_at"))
        if created and created <= commented_at:
            continue
        verdict = _classify_comment(c.get("body"), c.get("author_association"))
        if verdict == "engaged":
            return _promote_engaged(db, issue, reason="maintainer_reply")
        if verdict == "declined":
            return _decline(db, issue, reason="maintainer_declined")
        if (c.get("author_association") or "").upper() in _MAINTAINER_ASSOCIATIONS:
            saw_maintainer_neutral = True

    # --- no signal: nudge / stale logic ---
    nudge = (
        db.query(IssueComment)
        .filter(IssueComment.issue_id == issue.id, IssueComment.kind == "engagement_nudge")
        .order_by(IssueComment.id.desc())
        .first()
    )
    now = _utcnow()
    if nudge is None:
        if now - commented_at >= timedelta(days=settings.engagement_response_days):
            _post_nudge(db, repo, issue, gh)
            return "nudged"
        return "waiting"
    nudge_at = _aware(nudge.posted_at) or _aware(nudge.created_at) or now
    if now - nudge_at >= timedelta(days=settings.engagement_nudge_days):
        issue.status = "stale"
        db.commit()
        return "stale"
    # if a maintainer said something non-committal we keep waiting a bit longer
    _ = saw_maintainer_neutral
    return "waiting"


def _promote_engaged(db, issue: Issue, *, reason: str) -> str:
    issue.status = "engaged"
    db.commit()
    # Only one outstanding fix run per issue.
    existing = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.issue_id == issue.id,
            PipelineRun.kind == "issue_fix",
            PipelineRun.status.in_(("pending", "running", "paused")),
        )
        .first()
    )
    if existing is None:
        repo = db.query(Repository).filter(Repository.id == issue.repo_id).first()
        if repo and not repo.paused:
            try:
                enqueue_run(db, repo_id=issue.repo_id, kind="issue_fix", issue_id=issue.id)
                db.commit()
            except Exception as exc:  # ModeGateError → don't crash the poll loop
                from app.services.mode import ModeGateError

                if isinstance(exc, ModeGateError):
                    _log.info(
                        "issue %s engaged but fix not queued (commenting mode); "
                        "flip to dev mode and call /issues/%s/retry to run it",
                        issue.id, issue.id,
                    )
                else:
                    raise
    _log.info("issue %s engaged (%s)", issue.id, reason)
    return "engaged"


def _decline(db, issue: Issue, *, reason: str) -> str:
    issue.status = "declined"
    issue.abandon_reason = reason
    db.commit()
    _log.info("issue %s declined (%s)", issue.id, reason)
    return "declined"


def _post_nudge(db, repo: Repository, issue: Issue, gh: GitHubClient) -> None:
    c = IssueComment(issue_id=issue.id, kind="engagement_nudge", drafted_text=_NUDGE_TEXT)
    db.add(c)
    try:
        resp = gh.create_issue_comment(
            f"{repo.upstream_owner}/{repo.upstream_name}", issue.github_number, _NUDGE_TEXT
        )
        c.posted_text = _NUDGE_TEXT
        c.status = "posted"
        c.posted_url = resp.get("html_url")
        c.github_comment_id = resp.get("id")
    except GitHubError:
        c.status = "skipped"
    db.commit()


def _outstanding_count(db, *, repo_id: int | None = None) -> int:
    """Issues we've commented on and are still waiting on, plus engagement runs
    in flight. The cap is on un-answered first-contact comments."""
    iq = db.query(Issue).filter(Issue.status == "commented")
    if repo_id is not None:
        iq = iq.filter(Issue.repo_id == repo_id)
    commented = iq.count()
    rq = db.query(PipelineRun).filter(
        PipelineRun.kind == "engagement",
        PipelineRun.status.in_(("pending", "running", "paused")),
    )
    if repo_id is not None:
        rq = rq.filter(PipelineRun.repo_id == repo_id)
    in_flight = rq.count()
    return commented + in_flight


def kickoff_for_repo(repo_id: int, run_id: int | None = None) -> int:
    """Queue engagement (first-contact) runs for eligible `detected` issues,
    respecting per-repo and global outstanding-comment caps. Returns how many
    were queued. No-op unless `settings.auto_engage_after_onboarding`."""
    if not settings.auto_engage_after_onboarding:
        return 0
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo or repo.paused:
            return 0
        per_repo_budget = settings.max_outstanding_comments_per_repo - _outstanding_count(db, repo_id=repo_id)
        global_budget = settings.max_outstanding_comments_global - _outstanding_count(db)
        budget = max(0, min(per_repo_budget, global_budget))
        if budget <= 0:
            return 0
        fetch_limit = max(budget * 3, budget)
        candidates = (
            db.query(Issue)
            .filter(
                Issue.repo_id == repo_id,
                Issue.status == "detected",
                Issue.eligibility_verdict == "eligible",
            )
            .order_by(Issue.score.desc().nullslast())
            .limit(fetch_limit)
            .all()
        )
        user = db.query(User).filter(User.id == repo.user_id).first()
        gh = GitHubClient.for_user(user)
        our_logins = issue_preflight.user_logins(db, gh)
        queued = 0
        for issue in candidates:
            if queued >= budget:
                break
            existing_run = (
                db.query(PipelineRun)
                .filter(
                    PipelineRun.issue_id == issue.id,
                    PipelineRun.kind == "engagement",
                    PipelineRun.status.in_(("pending", "running", "paused")),
                )
                .first()
            )
            if existing_run is not None:
                continue
            decision = issue_preflight.preflight_issue(
                db,
                repo=repo,
                issue=issue,
                gh=gh,
                our_logins=our_logins,
                run_id=run_id,
            )
            if not decision.ok:
                continue
            enqueue_run(db, repo_id=repo_id, kind="engagement", issue_id=issue.id)
            queued += 1
        db.commit()
        if run_id is not None and queued:
            from app.log_bus import emit_log

            emit_log(run_id, "info", f"queued {queued} engagement run(s)", stage="kickoff_engagement")
        _log.info("kickoff_engagement repo=%s queued=%s", repo_id, queued)
        return queued
    finally:
        db.close()


def kickoff_engagement_for_all_repos_sync() -> dict[str, int]:
    """Periodic auto-engage: scan every alive, unpaused repo and queue
    engagement runs for the top eligible `detected` issues. Caps + the
    LLM engageability gate are the only brakes.

    No-op unless `settings.auto_engage_after_onboarding`. Designed to run as
    an ARQ cron so already-onboarded repos pick up new issues over time —
    `kickoff_engagement` (the onboarding stage) only fires once per onboarding.
    """
    if not settings.auto_engage_after_onboarding:
        return {"checked": 0, "queued": 0, "skipped_repos": 0}

    db = session_scope()
    try:
        repos = (
            db.query(Repository)
            .filter(Repository.paused.is_(False))
            .all()
        )
        if not repos:
            return {"checked": 0, "queued": 0, "skipped_repos": 0}

        # Global budget cuts the loop short.
        global_budget = settings.max_outstanding_comments_global - _outstanding_count(db)
        if global_budget <= 0:
            _log.info("auto_kickoff_engagement: global cap hit; skipping all")
            return {"checked": 0, "queued": 0, "skipped_repos": len(repos), "global_cap_hit": True}

        counts = {"checked": 0, "queued": 0, "skipped_repos": 0}
    finally:
        db.close()

    # Iterate outside the session — kickoff_for_repo opens its own session
    # and we want each repo's budget recomputed freshly (in case earlier repos
    # in the loop pushed us toward the global cap).
    for repo in repos:
        if counts["queued"] >= global_budget:
            counts["skipped_repos"] += 1
            continue
        counts["checked"] += 1
        try:
            queued = kickoff_for_repo(repo.id)
        except Exception as exc:  # pragma: no cover -- defensive
            _log.warning("auto_kickoff_engagement: repo %s failed: %s", repo.id, exc)
            counts["skipped_repos"] += 1
            continue
        counts["queued"] += queued
    _log.info("auto_kickoff_engagement: %s", counts)
    return counts


async def auto_kickoff_engagement(ctx: dict[str, Any]) -> dict[str, int]:
    return kickoff_engagement_for_all_repos_sync()


async def poll_engagement(ctx: dict[str, Any]) -> dict[str, int]:
    return poll_engagement_sync()


def poll_engagement_sync() -> dict[str, int]:
    db = session_scope()
    try:
        issues = db.query(Issue).filter(Issue.status == "commented").all()
        if not issues:
            return {"checked": 0, "engaged": 0, "declined": 0, "nudged": 0, "stale": 0}
        # one client per user is enough; build lazily
        user = db.query(User).first()
        gh = GitHubClient.for_user(user)
        our_logins = _our_logins(db)
        counts = {"checked": 0, "engaged": 0, "declined": 0, "nudged": 0, "stale": 0, "waiting": 0}
        for issue in issues:
            counts["checked"] += 1
            try:
                outcome = poll_one_issue(db, issue, gh, our_logins)
            except Exception as exc:  # pragma: no cover -- defensive
                _log.warning("engagement poll failed for issue %s: %s", issue.id, exc)
                continue
            if outcome in counts:
                counts[outcome] += 1
        _log.info("engagement poll: %s", counts)
        return counts
    finally:
        db.close()
