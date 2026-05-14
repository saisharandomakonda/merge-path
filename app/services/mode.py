"""Operating mode — `commenting` (safe, no PRs) vs `dev` (full).

Stored in `settings_kv` under key `operating_mode` so it's hot-swappable from
the UI without a restart. Read by the enqueue gate and the engagement poller.

See `build_docs/policies/engagement_voice.md` for the voice rationale.
"""

from __future__ import annotations

from app.db.models import SettingKV
from app.db.session import session_scope

OPERATING_MODE_KEY = "operating_mode"
DEFAULT_MODE = "commenting"
ALLOWED_MODES = ("commenting", "dev")
# Pipeline kinds blocked when in commenting mode.
RESTRICTED_KINDS = ("issue_fix", "no_brainer_fix")


class ModeGateError(Exception):
    """Raised when an operation is blocked by the current operating mode."""


def _read(db) -> str:
    row = db.query(SettingKV).filter(SettingKV.key == OPERATING_MODE_KEY).first()
    if row and isinstance(row.value, dict):
        v = row.value.get("v")
        if v in ALLOWED_MODES:
            return v
    return DEFAULT_MODE


def current_operating_mode() -> str:
    db = session_scope()
    try:
        return _read(db)
    finally:
        db.close()


def assert_kind_allowed(kind: str) -> None:
    """Raise ModeGateError if `kind` is restricted by the current mode."""
    if kind in RESTRICTED_KINDS and current_operating_mode() == "commenting":
        raise ModeGateError(
            f"operating in commenting mode; pipeline kind '{kind}' is disabled"
        )


def set_operating_mode(value: str) -> str:
    if value not in ALLOWED_MODES:
        raise ValueError(f"invalid mode: {value!r}; expected one of {ALLOWED_MODES}")
    db = session_scope()
    try:
        row = db.query(SettingKV).filter(SettingKV.key == OPERATING_MODE_KEY).first()
        if row:
            row.value = {"v": value}
        else:
            db.add(SettingKV(key=OPERATING_MODE_KEY, value={"v": value}))
        db.commit()
        return value
    finally:
        db.close()
