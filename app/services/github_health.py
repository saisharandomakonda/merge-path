"""Is GitHub actually reachable with a credential it accepts?

Every stage of this system reads from GitHub. When the PAT expires GitHub does
not refuse the call — it downgrades us to the anonymous 60/hour quota, and
every scan, preflight and investigation then fails on a timeout that names
nothing about credentials.

Left running in that state the system does not merely idle, it corrodes: on
2026-08-07 it recorded 3,129 failed runs against 70 successful ones and retired
37 repositories as ``exhausted_no_eligible_issues`` — a permanent-looking
verdict reached entirely from scans that could not read anything. The pool fell
from 84 repositories to 47 in a day of being blind.

So the answer to "GitHub is unavailable" is to stop, not to keep deciding. The
check is cached: a dead credential must not be re-probed once per run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import SettingKV, User
from app.utils.logging import get_logger

_log = get_logger(__name__)

HEALTH_KEY = "github:credential_health"
RECOVERED_AT_KEY = "github:recovered_at"
DEFAULT_MAX_AGE_MINUTES = 10


def _read_cache(db: Session, *, max_age_minutes: int) -> dict[str, Any] | None:
    row = db.query(SettingKV).filter(SettingKV.key == HEALTH_KEY).first()
    value = row.value if row else None
    if not isinstance(value, dict):
        return None
    checked_at = value.get("checked_at")
    if not checked_at:
        return None
    try:
        stamp = datetime.fromisoformat(str(checked_at))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    if stamp < datetime.now(UTC) - timedelta(minutes=max_age_minutes):
        return None
    return value


def _write_cache(db: Session, payload: dict[str, Any]) -> None:
    row = db.query(SettingKV).filter(SettingKV.key == HEALTH_KEY).first()
    if row is None:
        db.add(SettingKV(key=HEALTH_KEY, value=payload))
    else:
        row.value = payload
    db.flush()


def credential_ok(db: Session, *, max_age_minutes: int = DEFAULT_MAX_AGE_MINUTES) -> bool:
    """True when GitHub still accepts our token. Cached, and fails open.

    Fails open deliberately: an unreachable probe (network blip, our own bug)
    must not become a second outage on top of the first. Only a definite
    "GitHub is not accepting this" stops the system.
    """
    cached = _read_cache(db, max_age_minutes=max_age_minutes)
    if cached is not None:
        return bool(cached.get("ok", True))

    from app.services.github_client import GitHubClient

    try:
        user = db.query(User).first()
        health = GitHubClient.for_user(user).credential_health()
        ok = bool(health.get("ok"))
        reason = health.get("reason")
    except Exception as exc:  # a broken probe is not evidence of a broken token
        _log.warning("github credential probe failed: %s", type(exc).__name__)
        return True

    # Only a definite "GitHub is not accepting this identity" may stop the
    # system. An unreadable body, a 5xx, or a network blip is our probe or
    # GitHub having a bad moment — failing closed on those would add a second
    # outage on top of the first.
    definite_rejections = {"token_expired", "account_restricted", "pat_invalid"}
    if not ok and reason not in definite_rejections:
        _log.warning("github credential probe indeterminate (%s); assuming ok", reason)
        return True

    # A not-ok → ok transition is the moment access came back — after an
    # expiry, or after GitHub lifted an account restriction. Stamp it: the
    # outbox reads this to ramp volume up gently instead of resuming at the
    # rate that got the account restricted in the first place.
    previous = db.query(SettingKV).filter(SettingKV.key == HEALTH_KEY).first()
    was_ok = bool((previous.value or {}).get("ok", True)) if previous else True
    _write_cache(
        db,
        {"ok": ok, "reason": reason, "checked_at": datetime.now(UTC).isoformat()},
    )
    if ok and not was_ok:
        stamp = {"at": datetime.now(UTC).isoformat()}
        row = db.query(SettingKV).filter(SettingKV.key == RECOVERED_AT_KEY).first()
        if row is None:
            db.add(SettingKV(key=RECOVERED_AT_KEY, value=stamp))
        else:
            row.value = stamp
        db.flush()
        _log.warning("github access recovered; recovery ramp caps now apply")
    if not ok:
        _log.warning("github credential rejected (%s); pausing work that needs it", reason)
    return ok


def credential_known_bad(db: Session, *, max_age_minutes: int = DEFAULT_MAX_AGE_MINUTES) -> bool:
    """True only when a fresh cache already says GitHub refused us.

    Read-only on purpose. ``credential_ok`` probes and writes the cache when it
    is stale, which is right for the paths that are about to call GitHub — but
    a background sweep that merely wants to know whether to queue work must not
    become a second writer. On 2026-08-12 it did, and its uncommitted
    ``settings_kv`` insert deadlocked against the caller's own transaction.

    Unknown means "carry on": the outbox and the scheduler refresh this cache
    on their own cadence, so a sweep can safely piggyback on what they learned
    and default to working when nothing is recorded.
    """
    cached = _read_cache(db, max_age_minutes=max_age_minutes)
    if cached is None:
        return False
    return not bool(cached.get("ok", True))


def in_recovery_ramp(db: Session) -> bool:
    """True while we are inside the post-recovery caution window.

    The account was restricted on 2026-08-07 after ~900 comments and ~190 PRs
    in a week. Whatever GitHub's exact threshold is, resuming at full volume
    the moment access returns is the one move guaranteed to re-trip it — and a
    second strike is much harder to appeal. Configurable via
    ``recovery_ramp_days``; 0 disables the ramp entirely.
    """
    if settings.recovery_ramp_days <= 0:
        return False
    row = db.query(SettingKV).filter(SettingKV.key == RECOVERED_AT_KEY).first()
    at = (row.value or {}).get("at") if row else None
    if not at:
        return False
    try:
        stamp = datetime.fromisoformat(str(at))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp >= datetime.now(UTC) - timedelta(days=settings.recovery_ramp_days)
