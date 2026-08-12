"""Engagement poller — watches `commented` issues for a maintainer signal.

For each issue we've left a first-contact comment on (see
`build_docs/policies/engagement_voice.md` and `specs/02`):

  - explicit maintainer invitation or assignment to us   → `engaged`, queue issue_fix
  - maintainer says duplicate / won't fix / out of scope → `declined`
  - reputation or policy warning                         → `declined`, pause repository
  - someone else assigned                                → `declined` (taken)
  - silence past the response plus grace window          → `stale` without another comment

Runs periodically (ARQ cron) alongside the traction poller.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select

from app.config import settings
from app.db.models import Issue, IssueComment, PipelineRun, Repository, User
from app.db.session import session_scope
from app.pipeline.queue import enqueue_run
from app.services import issue_preflight
from app.services.engagement_results import record_engagement_snapshot
from app.services.github_client import GitHubClient, GitHubError
from app.services.reply_signals import STOP_SIGNALS, classify_reply
from app.services.runtime_settings import get_runtime_setting
from app.utils.logging import get_logger

_log = get_logger(__name__)

_MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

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
    """Compatibility wrapper for the conservative reply-intent classifier."""
    if (association or "").upper() not in _MAINTAINER_ASSOCIATIONS:
        return None
    signal = classify_reply(body, association, "maintainer")
    if signal.signal == "explicit_go_ahead":
        return "engaged"
    if signal.signal in STOP_SIGNALS:
        return "declined"
    return None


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
    else:
        record_engagement_snapshot(
            db,
            issue=issue,
            first_contact=first_contact,
            comments=comments,
            our_comment_ids=our_comment_ids,
            our_logins=our_logins,
        )
        db.commit()
    latest_decisive: tuple[datetime, str, str] | None = None
    for c in comments:
        cid = c.get("id")
        if cid in our_comment_ids:
            continue
        created = _parse_iso(c.get("created_at"))
        if created and created <= commented_at:
            continue
        association = (c.get("author_association") or "").upper()
        if association not in _MAINTAINER_ASSOCIATIONS:
            continue
        signal = classify_reply(c.get("body"), association, "maintainer")
        comparable_at = created or commented_at
        if signal.signal in {"reputation_warning", "policy_objection"}:
            return _decline(
                db,
                issue,
                reason=signal.signal,
                repo=repo,
                pause_repo=True,
            )
        if signal.signal == "explicit_go_ahead" and (
            latest_decisive is None or comparable_at >= latest_decisive[0]
        ):
            latest_decisive = (comparable_at, "engaged", signal.signal)
        elif signal.signal in STOP_SIGNALS and (
            latest_decisive is None or comparable_at >= latest_decisive[0]
        ):
            latest_decisive = (comparable_at, "declined", signal.signal)

    if latest_decisive is not None:
        if latest_decisive[1] == "engaged":
            return _promote_engaged(db, issue, reason=latest_decisive[2])
        return _decline(db, issue, reason=latest_decisive[2])

    # --- no signal: wait without adding a generic follow-up ---
    nudge = (
        db.query(IssueComment)
        .filter(IssueComment.issue_id == issue.id, IssueComment.kind == "engagement_nudge")
        .order_by(IssueComment.id.desc())
        .first()
    )
    now = _utcnow()
    if nudge is None:
        stale_after = timedelta(
            days=settings.engagement_response_days + settings.engagement_nudge_days
        )
        if now - commented_at >= stale_after:
            issue.status = "stale"
            issue.abandon_reason = "no_response_without_nudge"
            db.commit()
            return "stale"
        return "waiting"
    nudge_at = _aware(nudge.posted_at) or _aware(nudge.created_at) or now
    if now - nudge_at >= timedelta(days=settings.engagement_nudge_days):
        issue.status = "stale"
        db.commit()
        return "stale"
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


def _decline(
    db,
    issue: Issue,
    *,
    reason: str,
    repo: Repository | None = None,
    pause_repo: bool = False,
) -> str:
    issue.status = "declined"
    issue.abandon_reason = reason
    if pause_repo and repo is not None:
        repo.paused = True
        repo.pause_reason = f"maintainer_{reason}"
    db.commit()
    _log.info("issue %s declined (%s)", issue.id, reason)
    return "declined"


def _outstanding_comment_cutoff(db) -> datetime | None:
    hours = _runtime_int(
        db,
        "outstanding_comment_window_hours",
        settings.outstanding_comment_window_hours,
    )
    if hours <= 0:
        return None
    return _utcnow() - timedelta(hours=hours)


def _outstanding_count(db, *, repo_id: int | None = None) -> int:
    """Recent unanswered first-contact comments plus engagement runs in flight.

    Old unanswered comments are still monitored by poll_engagement, but they no
    longer freeze the new-comment budget forever.
    """
    iq = db.query(Issue).filter(Issue.status == "commented")
    if repo_id is not None:
        iq = iq.filter(Issue.repo_id == repo_id)
    cutoff = _outstanding_comment_cutoff(db)
    if cutoff is not None:
        recent_comments = (
            select(IssueComment.issue_id)
            .filter(
                IssueComment.kind == "first_contact",
                IssueComment.status == "posted",
                or_(
                    IssueComment.posted_at >= cutoff,
                    IssueComment.posted_at.is_(None) & (IssueComment.created_at >= cutoff),
                ),
            )
        )
        iq = iq.filter(Issue.id.in_(recent_comments))
    commented = iq.count()
    rq = db.query(PipelineRun).filter(
        PipelineRun.kind == "engagement",
        PipelineRun.status.in_(("pending", "running", "paused")),
    )
    if repo_id is not None:
        rq = rq.filter(PipelineRun.repo_id == repo_id)
    in_flight = rq.count()
    return commented + in_flight


def _release_stale_engagement_runs(db) -> int:
    hours = _runtime_int(db, "stale_engagement_run_hours", settings.stale_engagement_run_hours)
    if hours <= 0:
        return 0
    cutoff = _utcnow() - timedelta(hours=hours)
    now = _utcnow()
    released = 0
    runs = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.kind == "engagement",
            PipelineRun.status.in_(("pending", "running", "paused")),
        )
        .all()
    )
    for run in runs:
        active_at = _aware(run.started_at) or _aware(run.created_at)
        if active_at is None or active_at >= cutoff:
            continue
        run.status = "failed"
        run.error = "stale_engagement_run_released"
        run.finished_at = now
        released += 1
    if released:
        db.commit()
        _log.warning("released %s stale engagement run(s)", released)
    return released


def release_orphaned_engagement_runs_sync() -> int:
    """Release engagement runs left running by a previous worker process.

    ARQ jobs do not keep executing after a systemd restart, but the DB row can
    remain `running`. Those rows must not block cadence or per-repo budgets.
    """
    db = session_scope()
    try:
        now = _utcnow()
        runs = (
            db.query(PipelineRun)
            .filter(PipelineRun.kind == "engagement", PipelineRun.status == "running")
            .all()
        )
        for run in runs:
            run.status = "failed"
            run.error = "worker_restart_released"
            run.finished_at = now
        if runs:
            db.commit()
            _log.warning("released %s orphaned engagement run(s)", len(runs))
        return len(runs)
    finally:
        db.close()


def _runtime_bool(db, key: str, default: bool) -> bool:
    return bool(get_runtime_setting(db, key, default))


def _runtime_int(db, key: str, default: int) -> int:
    try:
        return max(0, int(get_runtime_setting(db, key, default)))
    except (TypeError, ValueError):
        return default


def _last_engagement_action_at(db, *, repo_id: int | None = None) -> datetime | None:
    """Most recent first-contact post or queued/running engagement run."""
    comment_q = (
        db.query(IssueComment)
        .join(Issue, Issue.id == IssueComment.issue_id)
        .filter(IssueComment.kind == "first_contact", IssueComment.status == "posted")
    )
    if repo_id is not None:
        comment_q = comment_q.filter(Issue.repo_id == repo_id)
    comment_moments = [
        dt
        for comment in comment_q.all()
        for dt in (_aware(comment.posted_at) or _aware(comment.created_at),)
        if dt is not None
    ]

    run_q = db.query(PipelineRun).filter(
        PipelineRun.kind == "engagement",
        PipelineRun.status.in_(("pending", "running", "paused")),
    )
    if repo_id is not None:
        run_q = run_q.filter(PipelineRun.repo_id == repo_id)
    run_moments = [
        dt
        for run in run_q.all()
        for dt in (_aware(run.created_at) or _aware(run.started_at),)
        if dt is not None
    ]

    candidates = comment_moments + run_moments
    return max(candidates) if candidates else None


def _global_cadence_wait_seconds(db) -> int:
    interval_minutes = _runtime_int(
        db,
        "comment_global_min_interval_minutes",
        settings.comment_global_min_interval_minutes,
    )
    if interval_minutes <= 0:
        return 0
    last = _last_engagement_action_at(db)
    if last is None:
        return 0
    remaining = timedelta(minutes=interval_minutes) - (_utcnow() - last)
    return max(0, int(remaining.total_seconds()))


def _round_robin_repo_ids(db) -> list[int]:
    repos = db.query(Repository).filter(Repository.paused.is_(False)).all()
    ranked = [
        (
            _last_engagement_action_at(db, repo_id=repo.id) or datetime.min.replace(tzinfo=UTC),
            repo.id,
        )
        for repo in repos
    ]
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [repo_id for _, repo_id in ranked]


def kickoff_for_repo(
    repo_id: int,
    run_id: int | None = None,
    *,
    max_to_queue: int = 1,
    diagnostics: dict[str, Any] | None = None,
) -> int:
    """Queue engagement (first-contact) runs for eligible `detected` issues,
    respecting round-robin cadence plus per-repo/global outstanding caps.
    Returns how many were queued."""
    db = session_scope()
    try:
        if diagnostics is not None:
            diagnostics.clear()
            diagnostics["repo_id"] = repo_id
        if max_to_queue <= 0:
            if diagnostics is not None:
                diagnostics["outcome"] = "no_requested_capacity"
            return 0
        _release_stale_engagement_runs(db)
        if not _runtime_bool(db, "auto_engage_after_onboarding", settings.auto_engage_after_onboarding):
            if diagnostics is not None:
                diagnostics["outcome"] = "auto_engage_disabled"
            return 0
        wait_seconds = _global_cadence_wait_seconds(db)
        if wait_seconds > 0:
            if run_id is not None:
                from app.log_bus import emit_log

                emit_log(
                    run_id,
                    "info",
                    f"engagement cadence active; next queue in ~{wait_seconds}s",
                    stage="kickoff_engagement",
                )
            if diagnostics is not None:
                diagnostics.update(outcome="cadence_wait", cadence_wait_seconds=wait_seconds)
            return 0
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo or repo.paused:
            if diagnostics is not None:
                diagnostics["outcome"] = "repo_missing_or_paused"
            return 0
        # The hourly cron that calls this is gated, but the onboarding/rescan
        # stage calls it too — so with the credential rejected the rescans that
        # succeed kept spawning engagement runs that could only abandon at
        # preflight: 130 an hour on 2026-08-12, every one of them doomed before
        # it started. Read-only check; the probing variant would make this a
        # second writer inside somebody else's transaction.
        from app.services.github_health import credential_known_bad

        if credential_known_bad(db):
            if diagnostics is not None:
                diagnostics["outcome"] = "github_credential_rejected"
            return 0
        per_repo_cap = _runtime_int(
            db, "max_outstanding_comments_per_repo", settings.max_outstanding_comments_per_repo
        )
        global_cap = _runtime_int(
            db, "max_outstanding_comments_global", settings.max_outstanding_comments_global
        )
        per_repo_budget = per_repo_cap - _outstanding_count(db, repo_id=repo_id)
        global_budget = global_cap - _outstanding_count(db)
        budget = max(0, min(per_repo_budget, global_budget, max_to_queue))
        if budget <= 0:
            if diagnostics is not None:
                diagnostics["outcome"] = (
                    "global_outstanding_cap" if global_budget <= 0 else "repo_outstanding_cap"
                )
            return 0
        fetch_limit = max(budget * 10, 10)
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
        if diagnostics is not None:
            diagnostics["eligible_candidates"] = len(candidates)
        if not candidates:
            if diagnostics is not None:
                diagnostics["outcome"] = "no_eligible_candidates"
            return 0
        user = db.query(User).filter(User.id == repo.user_id).first()
        gh = GitHubClient.for_user(user)
        our_logins = issue_preflight.user_logins(db, gh)
        queued = 0
        rejection_reasons: dict[str, int] = {}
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
                rejection_reasons["candidate_already_running"] = (
                    rejection_reasons.get("candidate_already_running", 0) + 1
                )
                continue
            local_decision = issue_preflight.prefilter_engagement_candidate(
                db,
                issue,
                run_id=run_id,
            )
            if not local_decision.ok:
                reason = local_decision.reason or "local_prefilter_rejected"
                rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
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
                reason = decision.reason or "github_preflight_rejected"
                rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
                continue
            enqueue_run(db, repo_id=repo_id, kind="engagement", issue_id=issue.id)
            queued += 1
        db.commit()
        if diagnostics is not None:
            diagnostics["queued"] = queued
            diagnostics["candidate_rejections"] = rejection_reasons
            diagnostics["outcome"] = "queued" if queued else "candidates_rejected"
        if run_id is not None and queued:
            from app.log_bus import emit_log

            emit_log(run_id, "info", f"queued {queued} engagement run(s)", stage="kickoff_engagement")
        _log.info("kickoff_engagement repo=%s queued=%s", repo_id, queued)
        return queued
    finally:
        db.close()


def _finish_engagement_sweep(result: dict[str, Any]) -> dict[str, Any]:
    try:
        from app.services.operations_health import record_engagement_sweep

        record_engagement_sweep(result)
    except Exception as exc:  # pragma: no cover - telemetry must not stop scheduling
        _log.warning("engagement sweep snapshot failed: %s", exc)
    _log.info("auto_kickoff_engagement: %s", result)
    return result


def kickoff_engagement_for_all_repos_sync() -> dict[str, Any]:
    """Periodic auto-engage: scan every alive, unpaused repo and queue
    at most one engagement run, choosing the repo with the oldest/no recent
    engagement first. Caps, cadence, preflight, and the LLM engageability gate
    are the brakes.

    No-op unless `settings.auto_engage_after_onboarding`. Designed to run as
    an ARQ cron so already-onboarded repos pick up new issues over time —
    `kickoff_engagement` (the onboarding stage) only fires once per onboarding.
    """
    db = session_scope()
    try:
        released = _release_stale_engagement_runs(db)
        # Engagement reads issues and threads from GitHub before it can decide
        # anything. With a rejected credential every run abandons after burning
        # a slot — 242 of them in two hours on 2026-08-07 — and none of it can
        # produce work. Same rule as contribution scheduling: stop, don't churn.
        from app.services.github_health import credential_ok

        if not credential_ok(db):
            _log.warning("engagement idle: GitHub is not accepting our credential")
            return _finish_engagement_sweep({
                "checked": 0,
                "queued": 0,
                "skipped_repos": 0,
                "stale_runs_released": released,
                "blocked_reasons": {"github_credential_rejected": 1},
            })
        if not _runtime_bool(db, "auto_engage_after_onboarding", settings.auto_engage_after_onboarding):
            return _finish_engagement_sweep({
                "checked": 0,
                "queued": 0,
                "skipped_repos": 0,
                "stale_runs_released": released,
                "blocked_reasons": {"auto_engage_disabled": 1},
            })

        repo_ids = _round_robin_repo_ids(db)
        if not repo_ids:
            return _finish_engagement_sweep({
                "checked": 0,
                "queued": 0,
                "skipped_repos": 0,
                "stale_runs_released": released,
                "blocked_reasons": {"no_unpaused_repositories": 1},
            })

        wait_seconds = _global_cadence_wait_seconds(db)
        if wait_seconds > 0:
            _log.info("auto_kickoff_engagement: cadence wait %ss", wait_seconds)
            return _finish_engagement_sweep({
                "checked": 0,
                "queued": 0,
                "skipped_repos": len(repo_ids),
                "cadence_wait_seconds": wait_seconds,
                "stale_runs_released": released,
                "blocked_reasons": {"cadence_wait": len(repo_ids)},
            })

        # Global budget cuts the loop short.
        global_cap = _runtime_int(
            db, "max_outstanding_comments_global", settings.max_outstanding_comments_global
        )
        global_budget = global_cap - _outstanding_count(db)
        if global_budget <= 0:
            _log.info("auto_kickoff_engagement: global cap hit; skipping all")
            return _finish_engagement_sweep({
                "checked": 0,
                "queued": 0,
                "skipped_repos": len(repo_ids),
                "global_cap_hit": True,
                "stale_runs_released": released,
                "blocked_reasons": {"global_outstanding_cap": len(repo_ids)},
            })

        counts: dict[str, Any] = {
            "checked": 0,
            "queued": 0,
            "skipped_repos": 0,
            "stale_runs_released": released,
            "blocked_reasons": {},
            "candidate_rejections": {},
        }
    finally:
        db.close()

    # Iterate outside the session — kickoff_for_repo opens its own session
    # and we want each repo's budget recomputed freshly (in case earlier repos
    # in the loop pushed us toward the global cap).
    for idx, repo_id in enumerate(repo_ids):
        if counts["queued"] >= min(global_budget, 1):
            counts["skipped_repos"] += len(repo_ids) - idx
            continue
        counts["checked"] += 1
        diagnostics: dict[str, Any] = {}
        try:
            queued = kickoff_for_repo(repo_id, max_to_queue=1, diagnostics=diagnostics)
        except Exception as exc:  # pragma: no cover -- defensive
            _log.warning("auto_kickoff_engagement: repo %s failed: %s", repo_id, exc)
            counts["skipped_repos"] += 1
            blocked = counts["blocked_reasons"]
            blocked["repo_error"] = blocked.get("repo_error", 0) + 1
            continue
        counts["queued"] += queued
        if not queued:
            outcome = diagnostics.get("outcome", "unknown")
            blocked = counts["blocked_reasons"]
            blocked[outcome] = blocked.get(outcome, 0) + 1
        for reason, amount in diagnostics.get("candidate_rejections", {}).items():
            rejected = counts["candidate_rejections"]
            rejected[reason] = rejected.get(reason, 0) + amount
        if queued:
            counts["skipped_repos"] += len(repo_ids) - idx - 1
            break
    return _finish_engagement_sweep(counts)


async def auto_kickoff_engagement(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.pipeline.queue import offload

    return await offload(kickoff_engagement_for_all_repos_sync)


async def poll_engagement(ctx: dict[str, Any]) -> dict[str, int]:
    from app.pipeline.queue import offload

    return await offload(poll_engagement_sync)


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
