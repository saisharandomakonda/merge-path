"""F1: the outbox executor — the piece that lets the system actually act.

QA finding Q7: proposals reached ``allowed`` and then sat forever, because
nothing in the codebase ever called the Public Action Gateway.  The
transactional-outbox design (spec 08) requires exactly this sweep:

1. every ``allowed`` proposal without an outbox row is queued, with freshness
   taken from its own immutable evidence bundle;
2. every ``requested`` outbox row is executed through the gateway, which
   re-verifies review status, the write switch, and idempotency before any
   network call.

The sweep never widens permissions — a proposal that is not ``allowed`` is
untouchable here, and a failed execution stays visible instead of being
retried hot.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ActionProposal, EvidenceBundle, PublicAction
from app.schemas.ledger import ProposalFreshness
from app.services.action_ledger import queue_public_action
from app.services.pacing import spacing_hold
from app.services.public_action_gateway import (
    PublicActionExecutionError,
    PublicActionGatewayNotReady,
    execute_public_action,
)
from app.utils.logging import get_logger

_log = get_logger(__name__)


def _freshness_from_evidence(evidence: EvidenceBundle) -> ProposalFreshness:
    return ProposalFreshness.model_validate(
        {
            "upstream_commit_sha": evidence.upstream_commit_sha,
            "issue_snapshot_hash": evidence.issue_snapshot_hash,
            "thread_snapshot_hash": evidence.thread_snapshot_hash,
            "repo_playbook_version_id": evidence.repo_playbook_version_id,
        }
    )


def review_pending_proposals(db: Session, *, limit: int = 10) -> dict[str, int]:
    """Run independent review over proposals no pipeline stage will visit.

    Sweep-drafted proposals (promise withdrawals, future ad-hoc replies) are
    created outside a run, so the pipeline's review stage never sees them.
    The reviewers themselves stay the only authority — this just invokes them.
    """
    from app.services.independent_review import review_proposal

    outcomes: dict[str, int] = {}
    rows = (
        db.query(ActionProposal)
        .filter(ActionProposal.status.in_(("draft", "reviewing")))
        .order_by(ActionProposal.id.asc())
        .limit(limit)
        .all()
    )
    for proposal in rows:
        try:
            status = review_proposal(db, proposal_id=proposal.id)
        except Exception as exc:
            _log.warning("sweep review failed proposal=%s: %s", proposal.id, exc)
            continue
        outcomes[status] = outcomes.get(status, 0) + 1
    return outcomes


def queue_allowed_proposals(db: Session, *, limit: int = 10) -> list[int]:
    """Create outbox rows for allowed proposals that have none yet.

    Freshest first: an old proposal that cannot be sent (expired, stale
    evidence) must never delay a new one. Refused proposals are invalidated so
    they leave the pool — on 2026-08-01 a head of ~160 expired-but-still-
    ``allowed`` rows blocked the queue and 1,500+ approved comments sat unsent
    for hours.
    """
    from app.services.action_ledger import ProposalNotExecutableError

    queued: list[int] = []
    rows = (
        db.query(ActionProposal)
        .filter(ActionProposal.status == "allowed")
        .order_by(ActionProposal.id.desc())
        .limit(limit * 4)
        .all()
    )
    for proposal in rows:
        if len(queued) >= limit:
            break
        existing = (
            db.query(PublicAction)
            .filter(PublicAction.proposal_id == proposal.id)
            .first()
        )
        if existing is not None:
            continue
        if proposal.issue_id is not None:
            # One action of a kind per issue thread, ever — a first-pass and a
            # retry-pass proposal for the same issue must never both post
            # (observed duplicate comments on 2026-07-31).
            sibling = (
                db.query(PublicAction)
                .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
                .filter(
                    ActionProposal.issue_id == proposal.issue_id,
                    PublicAction.action_type == proposal.action_type,
                    PublicAction.status.in_(("requested", "executing", "succeeded")),
                )
                .first()
            )
            if sibling is not None:
                proposal.status = "invalidated"
                proposal.invalidated_reason = "duplicate_action_for_issue"
                continue
        evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id)
        if evidence is None:
            continue
        try:
            action = queue_public_action(
                db,
                proposal_id=proposal.id,
                freshness=_freshness_from_evidence(evidence),
            )
        except ProposalNotExecutableError as exc:
            # Not sendable now means not sendable ever (expired / stale /
            # failed verification): retire it so it cannot clog the queue.
            if proposal.status == "allowed":
                proposal.status = "invalidated"
                proposal.invalidated_reason = f"outbox_refused: {str(exc)[:160]}"
            _log.warning("outbox refused proposal=%s: %s", proposal.id, exc)
            continue
        except Exception as exc:
            # Unexpected (e.g. transient DB error): keep the proposal, retry
            # next sweep.
            _log.warning(
                "outbox queue errored proposal=%s: %s: %s",
                proposal.id,
                type(exc).__name__,
                exc,
            )
            continue
        queued.append(action.id)
        _log.info("outbox_queued", extra={"proposal_id": proposal.id, "action_id": action.id})
    return queued


_COMMENT_TYPES = ("ask_one_question", "reply_to_review")


def _sent_today(db: Session, *, action_types: tuple[str, ...], repo_id: int | None = None) -> int:
    """Count actions the system already sent since UTC midnight."""
    from datetime import UTC, datetime

    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    q = (
        db.query(PublicAction)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            PublicAction.status == "succeeded",
            PublicAction.executed_at >= midnight,
            PublicAction.action_type.in_(action_types),
        )
    )
    if repo_id is not None:
        q = q.filter(ActionProposal.repo_id == repo_id)
    return q.count()


def _effective_caps(db: Session) -> tuple[int, int]:
    """(comment cap, PR cap) for today, honouring the post-restriction ramp.

    For recovery_ramp_days after GitHub access comes back, the tighter
    recovery caps win over the configured ones. The account was restricted for
    volume once already; a second strike is far harder to appeal than a slow
    fortnight is to sit through.
    """
    from app.services.github_health import in_recovery_ramp
    from app.services.pacing import daily_send_budget

    comment_cap, pr_cap = daily_send_budget()
    if in_recovery_ramp(db):
        return (
            min(comment_cap, settings.recovery_daily_comment_cap),
            min(pr_cap, settings.recovery_daily_pr_cap),
        )
    return comment_cap, pr_cap


def _cap_reached(db: Session, action: PublicAction) -> str | None:
    """Politeness floor: daily global and per-repo caps, per action class."""
    comment_cap, pr_cap = _effective_caps(db)
    proposal = db.get(ActionProposal, action.proposal_id)
    repo_id = proposal.repo_id if proposal else None
    if action.action_type in _COMMENT_TYPES:
        if _sent_today(db, action_types=_COMMENT_TYPES) >= comment_cap:
            return "daily_comment_cap"
        if repo_id is not None and (
            _sent_today(db, action_types=_COMMENT_TYPES, repo_id=repo_id)
            >= settings.per_repo_daily_comment_cap
        ):
            return "per_repo_daily_comment_cap"
    elif action.action_type == "open_pr":
        if _sent_today(db, action_types=("open_pr",)) >= pr_cap:
            return "daily_pr_cap"
        if repo_id is not None and (
            _sent_today(db, action_types=("open_pr",), repo_id=repo_id)
            >= settings.per_repo_daily_pr_cap
        ):
            return "per_repo_daily_pr_cap"
    return None


RATE_LIMIT_COOLDOWN_KEY = "outbox:rate_limit_cooldown_until"
RATE_LIMIT_COOLDOWN_MINUTES = 20

# Only GitHub saying "you, everywhere, slow down" justifies pausing the queue.
# A bare 403 usually means "not on this thread" and must cost one action, not
# twenty minutes of everyone else's throughput.
_GLOBAL_THROTTLE_MARKERS = (
    "rate_limited",
    "secondary rate limit",
    "abuse detection",
    "exceeded a secondary",
    "too many requests",
)


def _is_global_throttle(code: str) -> bool:
    return any(marker in code for marker in _GLOBAL_THROTTLE_MARKERS)


def _cooldown_active(db: Session) -> int:
    """Minutes left on the secondary-rate-limit pause, 0 if none."""
    from datetime import UTC, datetime

    from app.db.models import SettingKV

    row = db.query(SettingKV).filter(SettingKV.key == RATE_LIMIT_COOLDOWN_KEY).first()
    until = (row.value or {}).get("until") if row else None
    if not until:
        return 0
    try:
        stamp = datetime.fromisoformat(str(until))
    except ValueError:
        return 0
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    remaining = (stamp - datetime.now(UTC)).total_seconds()
    return max(0, int(remaining // 60) + 1) if remaining > 0 else 0


def _start_cooldown(db: Session) -> None:
    from datetime import UTC, datetime, timedelta

    from app.db.models import SettingKV

    until = (datetime.now(UTC) + timedelta(minutes=RATE_LIMIT_COOLDOWN_MINUTES)).isoformat()
    row = db.query(SettingKV).filter(SettingKV.key == RATE_LIMIT_COOLDOWN_KEY).first()
    if row is None:
        db.add(SettingKV(key=RATE_LIMIT_COOLDOWN_KEY, value={"until": until}))
    else:
        row.value = {"until": until}
    _log.warning("outbox paused %d min: GitHub secondary rate limit", RATE_LIMIT_COOLDOWN_MINUTES)


def execute_requested_actions(db: Session, *, limit: int = 5) -> dict[str, Any]:
    """Drive requested outbox rows through the gateway, honouring daily caps.

    A capped action stays ``requested`` — it is not a failure, it simply waits
    for the next UTC day (or the next sweep for per-repo caps).
    """
    executed: list[dict[str, Any]] = []
    failed: list[int] = []
    capped: list[dict[str, Any]] = []
    # Retrying into an active secondary rate limit is what extends it. GitHub
    # answered "later"; asking again every minute burns attempts against
    # max_action_retries until real work is retired as permanently failed.
    cooling = _cooldown_active(db)
    if cooling:
        return {
            "executed": [],
            "failed": [],
            "capped": [],
            "writes_disabled": False,
            "rate_limit_cooldown_minutes": cooling,
        }
    # While the account is restricted, a write occasionally squeezes through
    # the anonymous quota — one did on 2026-08-08 — and lands shadow-banned:
    # posted, but invisible to everyone except us. Each such post is thrown-away
    # work that also worsens the record GitHub reviews at appeal time, so the
    # sender holds everything until the credential is accepted again.
    from app.services.github_health import credential_ok

    if not credential_ok(db):
        _log.warning("outbox holding: GitHub is not accepting our credential")
        return {
            "executed": [],
            "failed": [],
            "capped": [],
            "writes_disabled": False,
            "credential_rejected": True,
        }
    # Pull requests jump the comment queue. Strict FIFO put five approved PRs
    # behind 485 older comments — roughly eight hours at one send a minute —
    # even though a PR carries far more value and the pipeline produces only a
    # handful an hour. Comments are not starved by this: PR volume is bounded
    # upstream by how fast patches can be generated and validated.
    rows = (
        db.query(PublicAction)
        .filter(PublicAction.status == "requested")
        .order_by(
            case((PublicAction.action_type == "open_pr", 0), else_=1),
            PublicAction.requested_at.asc(),
        )
        .limit(max(limit * 20, 40))
        .all()
    )
    for action in rows:
        if len(executed) >= limit:
            break
        cap = _cap_reached(db, action)
        if cap is not None:
            # Skip, do not stop: one repo at its daily cap must never hold the
            # whole queue until midnight.
            capped.append({"action_id": action.id, "cap": cap})
            continue
        # Paced mode: the interval floor between consecutive sends of this
        # class. Skip rather than stop — comments and PRs run on independent
        # clocks, so a held comment must not delay a PR that is already clear.
        hold = spacing_hold(db, action)
        if hold is not None:
            capped.append({"action_id": action.id, "cap": hold})
            continue
        try:
            result = execute_public_action(db, public_action_id=action.id)
            executed.append(
                {"action_id": result.id, "type": result.action_type, "url": result.github_url}
            )
            _log.info(
                "public_action_executed",
                extra={"action_id": result.id, "url": result.github_url},
            )
        except PublicActionGatewayNotReady:
            # Writes are switched off in this environment: leave rows queued.
            return {
                "executed": executed,
                "failed": failed,
                "capped": capped,
                "writes_disabled": True,
            }
        except PublicActionExecutionError as exc:
            failed.append(action.id)
            _log.warning("public action %s failed: %s", action.id, exc)
            code = str(getattr(action, "last_error_code", "") or "").lower()
            if _is_global_throttle(code):
                _start_cooldown(db)
                break
            # Anything else — a locked conversation, an archived repo — is
            # about that one action. Pausing the whole queue for it throttled
            # 521 waiting comments down to three an hour (2026-08-04).
    return {"executed": executed, "failed": failed, "capped": capped, "writes_disabled": False}


_REVIVABLE_PREFIXES = ("local:", "forbidden", "rate_limited", "upstream_5xx", "network_error")


def _is_revivable(code: str) -> bool:
    from app.services.public_action_gateway import UNPUSHABLE_BRANCH_CODE

    if code == UNPUSHABLE_BRANCH_CODE:
        return False  # the commit is the problem; the same push fails forever
    return code.startswith(_REVIVABLE_PREFIXES)


def _recoverable_failure_rows(db: Session, *, limit: int) -> list[PublicAction]:
    rows = (
        db.query(PublicAction)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            PublicAction.status == "failed",
            ActionProposal.status.in_(("allowed", "queued")),
            PublicAction.attempt_count < settings.max_action_retries,
        )
        .order_by(PublicAction.id.desc())
        .limit(limit)
        .all()
    )
    return [a for a in rows if _is_revivable(str(a.last_error_code or ""))]


def count_recoverable_failures(db: Session, *, limit: int = 200) -> int:
    """How many failures a revival sweep would actually put back.

    The doctor counted every failed-but-unspent action instead, so 53 rows it
    could never revive (a structurally bad push, a rejected PR) made it name
    ``recoverable_failures`` the first broken link every single hour. A
    permanent false alarm is how a real one goes unnoticed.
    """
    return len(_recoverable_failure_rows(db, limit=limit))


def revive_recoverable_failures(db: Session, *, limit: int = 50) -> dict[str, Any]:
    """Put back actions that failed for a reason we have since fixed.

    A whole day's pull requests were retired as permanently failed because our
    own clone was pushing an oversized virtualenv. The proposal is still
    approved and the evidence still stands, so the work is not lost — only the
    delivery attempt was. Bounded by the same retry cap as any other attempt.
    """
    rows = _recoverable_failure_rows(db, limit=limit)
    revived = [a.id for a in rows]
    for action in rows:
        action.status = "requested"
    if revived:
        _log.info("revived %d recoverable outbox failures", len(revived))
    return {"revived": len(revived), "action_ids": revived[:20]}


def reconcile_inflight_actions(
    db: Session, *, stranded_minutes: int = 15, limit: int = 20
) -> dict[str, Any]:
    """Rescue rows stranded mid-flight, without ever double-posting.

    A worker that dies between "executing" and the receipt leaves the row in a
    non-terminal state that nothing ever revisits — a permanently lost action.
    A timeout leaves ``uncertain`` for the same reason. Both are resolved by
    asking GitHub what actually happened: if our content is already there the
    row is completed with the real URL, otherwise it goes back on the queue.
    """
    from datetime import UTC, datetime, timedelta

    from app.db.models import Repository, User
    from app.services.github_client import GitHubClient, GitHubError

    cutoff = datetime.now(UTC) - timedelta(minutes=stranded_minutes)
    rows = (
        db.query(PublicAction)
        .filter(
            PublicAction.status.in_(("executing", "uncertain")),
            PublicAction.requested_at <= cutoff,
        )
        .limit(limit)
        .all()
    )
    completed = 0
    requeued = 0
    for action in rows:
        proposal = db.get(ActionProposal, action.proposal_id)
        repo = db.get(Repository, proposal.repo_id) if proposal else None
        user = db.get(User, repo.user_id) if repo else None
        if proposal is None or repo is None or user is None:
            continue
        full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
        found_url: str | None = None
        try:
            client = GitHubClient.for_user(user)
            if action.action_type == "open_pr":
                head = f"{repo.fork_owner}:{(proposal.payload or {}).get('head', '')}"
                for pull in client.list_pulls_by_head(full_name, head):
                    found_url = pull.get("html_url")
                    action.github_resource_id = str(pull.get("number", ""))
                    break
            else:
                number = (proposal.payload or {}).get("issue_number")
                login = (user.github_username or "").lower()
                if number and login:
                    for comment in client.list_issue_comments(full_name, int(number), max_pages=1):
                        author = ((comment.get("user") or {}).get("login") or "").lower()
                        if author == login:
                            found_url = comment.get("html_url")
                            action.github_resource_id = str(comment.get("id", ""))
                            break
        except (GitHubError, Exception) as exc:  # reconcile again next hour
            _log.warning("reconcile lookup failed action=%s: %s", action.id, exc)
            continue

        if found_url:
            action.status = "succeeded"
            action.github_url = found_url
            action.executed_at = action.executed_at or datetime.now(UTC)
            completed += 1
            _log.info("reconciled stranded action %s as sent: %s", action.id, found_url)
        else:
            action.status = "requested"
            requeued += 1
            _log.info("reconciled stranded action %s back onto the queue", action.id)
    if completed or requeued:
        db.flush()
    return {"checked": len(rows), "completed": completed, "requeued": requeued}


def run_action_executor_prepare(db: Session) -> dict[str, Any]:
    """Judge and enqueue, but never send. Runs on the main worker."""
    if not settings.action_executor_enabled:
        return {"enabled": False, "reviewed": {}, "queued": []}
    reviewed = review_pending_proposals(db, limit=40)
    queued = queue_allowed_proposals(db, limit=40)
    return {"enabled": True, "reviewed": reviewed, "queued": queued}


def run_action_executor_send(db: Session) -> dict[str, Any]:
    """Send exactly one queued action. Runs on the dedicated outbox worker.

    One per minute is 60/hour, inside GitHub's ~80/hour secondary ceiling —
    a burst past it draws `forbidden` on everything and risks the account.
    """
    if not settings.action_executor_enabled:
        return {"enabled": False, "executed": [], "failed": []}
    return {"enabled": True, **execute_requested_actions(db, limit=1)}


def run_action_executor(db: Session) -> dict[str, Any]:
    """Prepare and send in one call (used by tests and manual sweeps)."""
    prepared = run_action_executor_prepare(db)
    if not prepared.get("enabled"):
        return {"enabled": False, "queued": [], "executed": [], "failed": []}
    sent = run_action_executor_send(db)
    return {**prepared, **{k: v for k, v in sent.items() if k != "enabled"}}


def drain_outbox_sync() -> dict[str, Any]:
    """Session-managing entry point for the outbox worker cron."""
    from app.db.session import session_scope

    db = session_scope()
    try:
        result = run_action_executor_send(db)
        db.commit()
        return result
    except Exception as exc:  # the next minute retries
        db.rollback()
        _log.warning("outbox drain failed: %s", exc)
        return {"enabled": True, "error": type(exc).__name__}
    finally:
        db.close()
