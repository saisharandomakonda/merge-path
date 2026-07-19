"""Fail-closed controls for external GitHub mutations.

Milestone 0 keeps all local, replay, and shadow operation read-only. The
environment-only switch is intentionally not exposed as a mutable API setting.
Later milestones may authorize individual outbox receipts, but they must still
pass this final process-level switch immediately before execution.
"""

from __future__ import annotations

from app.config import settings


class GitHubWritesDisabledError(RuntimeError):
    """Raised before an external GitHub mutation when the master switch is off."""

    def __init__(self, action: str) -> None:
        self.action = action
        super().__init__(f"GitHub write disabled: {action}")


def github_writes_enabled() -> bool:
    """Return the environment-controlled external-write state."""
    return bool(settings.github_writes_enabled)


def require_github_write(action: str) -> None:
    """Fail closed unless the process-level GitHub write switch is enabled."""
    if not github_writes_enabled():
        raise GitHubWritesDisabledError(action)
