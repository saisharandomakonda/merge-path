"""The autonomy doctor: hourly self-diagnosis and self-repair.

The owner's standing requirement is that the system never sits idle. Every
organ already has a local watchdog, but nothing asked the whole-system
question: *did any work actually reach GitHub in the last hour, and if not,
where exactly is the chain broken?*

This module does that once an hour. It walks a fixed diagnosis ladder from the
outside in — infrastructure, then the outbox, then review, then investigation,
then scheduling, then supply — stops at the first broken link, and applies one
bounded remediation for it. The ladder order matters: repairing supply is
pointless while the outbox is jammed, so the nearest-to-GitHub failure is
always fixed first.

Every remediation here is a *nudge to existing machinery*, never a shortcut
around it. Nothing in this module posts to GitHub, edits a proposal's verdict,
or bypasses the Public Action Gateway. If the doctor cannot fix a link it says
so plainly in the report, which is persisted for the dashboard.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    ActionProposal,
    Issue,
    PipelineRun,
    PublicAction,
    Repository,
    SettingKV,
    User,
)
from app.utils.logging import get_logger

_log = get_logger(__name__)

REPORT_KEY = "autonomy_doctor:last_report"
_COMMENT_TYPES = ("ask_one_question", "reply_to_review")
_ACTIVE = ("pending", "running", "paused")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    remediation: str | None = None


@dataclass
class Diagnosis:
    checks: list[Check] = field(default_factory=list)
    first_broken_link: str | None = None
    actions_taken: list[str] = field(default_factory=list)

    def record(self, check: Check) -> None:
        self.checks.append(check)
        if not check.ok and self.first_broken_link is None:
            self.first_broken_link = check.name
        if check.remediation:
            self.actions_taken.append(f"{check.name}: {check.remediation}")


def _since(hours: int = 1) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


def output_last_hour(db: Session) -> dict[str, int]:
    """Exactly what the Pulse dashboard's 1h window counts."""
    rows = (
        db.query(PublicAction)
        .filter(
            PublicAction.status == "succeeded",
            PublicAction.executed_at.isnot(None),
            PublicAction.executed_at >= _since(),
        )
        .all()
    )
    return {
        "comments": sum(1 for a in rows if a.action_type in _COMMENT_TYPES),
        "prs": sum(1 for a in rows if a.action_type == "open_pr"),
    }


# --- the ladder, outermost (closest to GitHub) first ----------------------


def _check_infrastructure(db: Session, dx: Diagnosis) -> None:
    usage = shutil.disk_usage(settings.workdir if settings.workdir.exists() else "/")
    used_pct = (usage.used / usage.total) * 100 if usage.total else 0.0
    remediation = None
    if used_pct >= settings.workspace_prune_threshold_percent:
        from app.services.working_pool import prune_workspace

        pruned = prune_workspace(db)
        remediation = f"pruned {len(pruned.get('pruned', []))} clones"
    dx.record(
        Check(
            "disk",
            used_pct < 90,
            f"{used_pct:.1f}% used",
            remediation,
        )
    )

    heartbeat = db.query(SettingKV).filter(SettingKV.key == "operations_worker_heartbeat").first()
    beat_at = (heartbeat.value or {}).get("at") if heartbeat else None
    fresh = False
    if beat_at:
        try:
            stamp = datetime.fromisoformat(str(beat_at))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            fresh = stamp >= datetime.now(UTC) - timedelta(minutes=10)
        except ValueError:
            fresh = False
    dx.record(Check("worker_heartbeat", fresh, str(beat_at or "never")))
    dx.record(_deployed_version_check())
    dx.record(_github_credential_check(db))


def _github_credential_check(db: Session) -> Check:
    """GitHub is the only thing this system reads from and writes to.

    When the PAT expires GitHub does not reject the call — it downgrades us to
    the anonymous 60/hour quota. Every run then dies at `preflight exceeded
    30s`, output goes to zero, and nothing anywhere names the credential. That
    cost a full day on 2026-08-07. No remediation exists: only the owner can
    mint a token, so the doctor's whole job here is to say so.
    """
    from app.services.github_client import GitHubClient

    try:
        user = db.query(User).first()
        health = GitHubClient.for_user(user).credential_health()
    except Exception as exc:
        return Check("github_credential", True, f"unchecked: {type(exc).__name__}")
    if health["ok"]:
        return Check(
            "github_credential",
            True,
            f"authenticated, {health.get('remaining')}/{health.get('limit')} REST calls left",
        )
    reason = str(health.get("reason") or "unknown")
    if reason == "account_restricted":
        # The one failure a new token cannot fix. We burned a replacement
        # token on 2026-08-07 before learning to tell these apart.
        return Check(
            "github_credential",
            False,
            "the GitHub ACCOUNT is restricted (valid token, anonymous quota, profile 404)",
            "owner action required: appeal at https://support.github.com/contact — "
            "a new token will not help",
        )
    return Check(
        "github_credential",
        False,
        f"GitHub is not accepting the token ({reason})",
        "owner action required: issue a new GitHub PAT",
    )


def _deployed_version_check() -> Check:
    """Is the running process actually the code that was last pushed?

    A fix that is committed, tested and pushed but never pulled onto the box
    looks identical to a fix that did not work: the metrics stay flat. That
    happened on 2026-08-04 and cost twenty minutes of chasing a bug that had
    already been fixed. The doctor only reports the drift — deploying is an
    infrastructure action, not something a watchdog should do on its own.
    """
    import subprocess
    from pathlib import Path

    source_root = Path(__file__).resolve().parents[2]

    def _git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", *args],
                cwd=str(source_root),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if not branch or branch == "HEAD":
        return Check("deployed_version", True, "not a tracked checkout")
    _git("fetch", "--quiet", "origin", branch)
    local = _git("rev-parse", "HEAD")
    remote = _git("rev-parse", f"origin/{branch}")
    if not local or not remote:
        return Check("deployed_version", True, "version unknown")
    if local == remote:
        return Check("deployed_version", True, f"{branch} @ {local[:8]} (current)")
    behind = _git("rev-list", "--count", f"HEAD..origin/{branch}") or "?"
    return Check(
        "deployed_version",
        False,
        f"{branch} @ {local[:8]} is {behind} commit(s) behind origin/{branch}",
        None,
    )


def _check_outbox(db: Session, dx: Diagnosis) -> None:
    """The last mile: rows that should have reached GitHub but did not."""
    from app.services.action_executor import (
        count_recoverable_failures,
        reconcile_inflight_actions,
        revive_recoverable_failures,
    )

    stranded = (
        db.query(PublicAction)
        .filter(PublicAction.status.in_(("executing", "uncertain")))
        .count()
    )
    remediation = None
    if stranded:
        result = reconcile_inflight_actions(db)
        remediation = (
            f"reconciled {result['completed']} sent, {result['requeued']} requeued"
        )
    dx.record(Check("stranded_actions", stranded == 0, f"{stranded} mid-flight", remediation))

    waiting = db.query(PublicAction).filter(PublicAction.status == "requested").count()
    # Diagnose only: the outbox worker owns the one paced path to GitHub, and a
    # second sender here would stack rates and trip the secondary limit.
    stalled_minutes = 0
    if waiting:
        latest = (
            db.query(PublicAction.executed_at)
            .filter(PublicAction.executed_at.isnot(None))
            .order_by(PublicAction.executed_at.desc())
            .first()
        )
        if latest and latest[0]:
            last = latest[0] if latest[0].tzinfo else latest[0].replace(tzinfo=UTC)
            stalled_minutes = int((datetime.now(UTC) - last).total_seconds() // 60)
    dx.record(
        Check(
            "outbox_queue",
            waiting == 0 or stalled_minutes < 10,
            f"{waiting} awaiting send, last send {stalled_minutes}m ago",
        )
    )

    # Approved work sitting in the graveyard because a bug we have since fixed
    # broke its delivery. The evidence is still valid; only the attempt failed.
    # Count only what a revival sweep would actually put back — see
    # count_recoverable_failures. Counting every spent failure made this the
    # reported first broken link every hour, with nothing to repair.
    dead = count_recoverable_failures(db)
    remediation = None
    if dead:
        result = revive_recoverable_failures(db)
        remediation = f"requeued {result['revived']} recoverable failures"
    dx.record(Check("recoverable_failures", dead == 0, f"{dead} retryable failures", remediation))


def _check_review(db: Session, dx: Diagnosis) -> None:
    """Proposals that never got a verdict, or got one and were never queued."""
    from app.services.action_executor import queue_allowed_proposals, review_pending_proposals

    unjudged = (
        db.query(ActionProposal)
        .filter(ActionProposal.status.in_(("draft", "reviewing")))
        .count()
    )
    remediation = None
    if unjudged:
        outcomes = review_pending_proposals(db, limit=40)
        remediation = f"reviewed {sum(outcomes.values())} proposals"
    dx.record(Check("unjudged_proposals", unjudged == 0, f"{unjudged} awaiting review", remediation))

    unqueued = (
        db.query(ActionProposal)
        .outerjoin(PublicAction, PublicAction.proposal_id == ActionProposal.id)
        .filter(ActionProposal.status == "allowed", PublicAction.id.is_(None))
        .count()
    )
    remediation = None
    if unqueued:
        queued = queue_allowed_proposals(db, limit=40)
        remediation = f"queued {len(queued)} approved actions"
    dx.record(Check("approved_not_queued", unqueued == 0, f"{unqueued} approved, unsent", remediation))


def _check_pipeline(db: Session, dx: Diagnosis) -> None:
    """Did the machine actually run anything, and did runs produce proposals?"""
    runs = db.query(PipelineRun).filter(PipelineRun.created_at >= _since()).count()
    stuck = (
        db.query(PipelineRun)
        .filter(
            PipelineRun.status == "running",
            PipelineRun.started_at <= datetime.now(UTC) - timedelta(hours=settings.stale_pipeline_run_hours),
        )
        .count()
    )
    remediation = None
    if stuck:
        from app.services.pipeline_maintenance import recover_stale_pipeline_runs_sync

        released = recover_stale_pipeline_runs_sync()
        remediation = f"released {released.get('released', 0)} stale runs"
    dx.record(Check("stale_runs", stuck == 0, f"{stuck} stuck running", remediation))

    proposals = (
        db.query(ActionProposal).filter(ActionProposal.created_at >= _since()).count()
    )
    dx.record(Check("runs_started", runs > 0, f"{runs} runs in the hour"))
    dx.record(Check("proposals_drafted", proposals > 0, f"{proposals} proposals in the hour"))

    # The code agent is the whole PR path. When its credential lapses every
    # invocation returns nothing, which for a full day looked exactly like the
    # model declining to change anything. No remediation exists — a key can
    # only be replaced by the owner — so the doctor's job is to say so loudly
    # instead of reporting a healthy hour of comments.
    from app.db.models import Patch

    recent = (
        db.query(Patch)
        .filter(Patch.created_at >= _since())
        .order_by(Patch.id.desc())
        .limit(20)
        .all()
    )
    codes = [str(p.error or "") for p in recent]
    no_credits = codes.count("codex_no_credits")
    auth_failed = codes.count("codex_auth_failed")
    empty = codes.count("empty_diff")
    blocked = no_credits + auth_failed
    # 80%, not 100%: a dead code agent still produces the occasional stray
    # non-empty result, and waiting for a perfect sweep of failures is how a
    # broken agent reads as healthy.
    starved = bool(recent) and (blocked > 0 or empty >= 0.8 * len(recent))
    if no_credits:
        detail = f"{no_credits} runs blocked: the code agent's account is out of credits"
    elif auth_failed:
        detail = f"{auth_failed} runs blocked: the code agent has no working credential"
    elif recent:
        detail = f"{empty}/{len(recent)} patches produced no diff"
    else:
        detail = "no patches attempted this hour"
    dx.record(
        Check(
            "code_agent",
            not starved,
            detail,
            "owner action required — nothing here can be repaired automatically"
            if blocked
            else None,
        )
    )


def _check_supply(db: Session, dx: Diagnosis) -> None:
    """Is there anything left to work on at all?"""
    candidates = (
        db.query(Issue)
        .filter(
            Issue.status == "detected",
            Issue.eligibility_verdict == "eligible",
            Issue.github_state == "open",
        )
        .count()
    )
    active_repos = db.query(Repository).filter(Repository.paused.is_(False)).count()
    remediation = None
    if candidates == 0:
        from app.services.pipeline_maintenance import _ensure_supply

        supply = _ensure_supply({"scheduled": 0})
        remediation = f"forced rescan of {len(supply.get('rescans_queued', []))} repos"
    dx.record(Check("candidate_issues", candidates > 0, f"{candidates} eligible", remediation))

    remediation = None
    if active_repos < 5:
        user = db.query(User).first()
        if user is not None:
            from app.services.working_pool import rotate_working_pool

            rotation = rotate_working_pool(db, user)
            remediation = f"rotated pool: +{rotation.get('promoted', 0)} repos"
    dx.record(Check("working_pool", active_repos >= 5, f"{active_repos} repos working", remediation))


def diagnose_and_heal(db: Session) -> dict[str, Any]:
    """One hourly pass. Always diagnoses; remediates only what is broken."""
    output = output_last_hour(db)
    dx = Diagnosis()

    _check_infrastructure(db, dx)
    _check_outbox(db, dx)
    _check_review(db, dx)
    _check_pipeline(db, dx)
    _check_supply(db, dx)

    produced = output["comments"] + output["prs"] > 0
    if produced:
        verdict = "healthy"
    elif dx.actions_taken:
        verdict = "recovering"
    else:
        verdict = "stalled"

    report = {
        "at": datetime.now(UTC).isoformat(),
        "output_last_hour": output,
        "verdict": verdict,
        "first_broken_link": dx.first_broken_link,
        "actions_taken": dx.actions_taken,
        "checks": [
            {"name": c.name, "ok": c.ok, "detail": c.detail, "remediation": c.remediation}
            for c in dx.checks
        ],
    }

    row = db.query(SettingKV).filter(SettingKV.key == REPORT_KEY).first()
    if row is None:
        db.add(SettingKV(key=REPORT_KEY, value=report))
    else:
        row.value = report
    db.flush()

    if verdict == "healthy":
        _log.info("autonomy doctor: healthy (%s)", output)
    else:
        _log.warning(
            "autonomy doctor: %s — first broken link=%s, actions=%s",
            verdict,
            dx.first_broken_link,
            dx.actions_taken or "none available",
        )
    return report


def last_report(db: Session) -> dict[str, Any] | None:
    row = db.query(SettingKV).filter(SettingKV.key == REPORT_KEY).first()
    return row.value if row else None


def run_autonomy_doctor_sync() -> dict[str, Any]:
    """Session-managing entry point for the hourly worker cron."""
    from app.db.session import session_scope

    db = session_scope()
    try:
        report = diagnose_and_heal(db)
        db.commit()
        return report
    except Exception as exc:  # a failed check must never kill the cron
        db.rollback()
        _log.warning("autonomy doctor failed: %s", exc)
        return {"verdict": "error", "error": type(exc).__name__}
    finally:
        db.close()


async def autonomy_doctor_job(ctx: dict[str, Any]) -> dict[str, Any]:
    """ARQ entry point."""
    from app.pipeline.queue import offload

    return await offload(run_autonomy_doctor_sync)
