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

    _write_cache(
        db,
        {"ok": ok, "reason": reason, "checked_at": datetime.now(UTC).isoformat()},
    )
    if not ok:
        _log.warning("github credential rejected (%s); pausing work that needs it", reason)
    return ok
