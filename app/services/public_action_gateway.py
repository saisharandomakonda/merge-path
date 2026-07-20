"""The sole future boundary for GitHub mutations.

M2 deliberately does not execute public actions.  It only prepares immutable
proposals for the independent-review milestone.  Keeping the no-execution
gateway in place makes it impossible for a pipeline stage to bypass the
ledger while the system is in local shadow mode.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.services.write_controls import github_writes_enabled


class PublicActionGatewayNotReady(RuntimeError):
    """Raised until independent review and final freshness checks exist."""


def execute_public_action(db: Session, *, public_action_id: int) -> None:
    """Reserve the only GitHub-write entry point for the later M3 gateway.

    The argument intentionally remains unused in M2: no proposal can reach
    GitHub before hard reviewers, outbox processing, a final GitHub re-read,
    and idempotency reconciliation are implemented.  The write switch is
    checked first so an accidental caller fails closed even during development.
    """

    del db, public_action_id
    if not github_writes_enabled():
        raise PublicActionGatewayNotReady("GitHub writes are disabled")
    raise PublicActionGatewayNotReady("M2 gateway execution is not implemented")
