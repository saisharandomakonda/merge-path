"""The sole boundary for GitHub mutations.

WP1 (dev-northstar): the gateway now executes queued outbox rows for real.
Every write still fails closed unless all of the following hold at the moment
of execution: the environment write switch is on, the proposal's review verdict
is ``allowed``, and the outbox row is in a non-terminal state.  Executing twice
is safe — a ``succeeded`` row is returned as-is and never replayed against
GitHub.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    ActionProposal,
    Issue,
    PublicAction,
    PullRequest,
    Repository,
    User,
)
from app.services.action_ledger import evaluate_proposal_reviews, redact_for_storage
from app.services.git_ops import push_branch_to_fork
from app.services.github_client import GitHubClient, GitHubError
from app.services.write_controls import github_writes_enabled
from app.utils.logging import get_logger

_log = get_logger(__name__)


class PublicActionGatewayNotReady(RuntimeError):
    """Raised when the environment-level write switch is off."""


class PublicActionExecutionError(RuntimeError):
    """Raised when an outbox row cannot (or must not) be executed."""


# GitHub rejects a push outright when an object in it breaks a hard limit.
# Nothing about the next attempt differs, so these must not be retried.
UNPUSHABLE_BRANCH_CODE = "local:unpushable_branch"
_UNPUSHABLE_MARKERS = (
    "gh.io/lfs",
    "exceeds github's file size limit",
    "file size limit",
    "gh001",
    "gh013",
    "push declined",
    "pre-receive hook declined",
)


def _is_unpushable_branch(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _UNPUSHABLE_MARKERS)


def ensure_fork(client: GitHubClient, full_name: str) -> None:
    """Request a fork of ``full_name`` for the authenticated user.

    Forking is infrastructure for the fork→upstream PR model rather than a
    public social action, but it is still a GitHub mutation — so it lives in
    this audited boundary and honours the environment write switch. GitHub
    creates forks asynchronously; callers must read the fork back and retry
    later if it is not visible yet.
    """
    if not github_writes_enabled():
        raise PublicActionGatewayNotReady("GitHub writes are disabled")
    client.fork_repo(full_name, default_branch_only=True)
    _log.info("fork_requested", extra={"repo": full_name})


def execute_public_action(
    db: Session, *, public_action_id: int, client: GitHubClient | None = None
) -> PublicAction:
    """Execute one queued outbox row against GitHub and record the receipt.

    Idempotent: a ``succeeded`` row returns immediately; a ``cancelled`` or
    ``executing`` row refuses.  Review status is re-evaluated at execution time
    so a proposal invalidated after queueing can never reach GitHub.
    """

    if not github_writes_enabled():
        raise PublicActionGatewayNotReady("GitHub writes are disabled")

    action = db.get(PublicAction, public_action_id)
    if action is None:
        raise PublicActionExecutionError("public action does not exist")
    if action.status == "succeeded":
        return action
    if action.status in {"cancelled", "executing"}:
        raise PublicActionExecutionError(f"public action is {action.status}")

    proposal = db.get(ActionProposal, action.proposal_id)
    if proposal is None:
        raise PublicActionExecutionError("proposal does not exist")
    if evaluate_proposal_reviews(db, proposal) != "allowed":
        action.status = "failed"
        action.last_error_code = "review_not_allowed"
        db.flush()
        raise PublicActionExecutionError("proposal is not allowed by review")

    repo = db.get(Repository, proposal.repo_id)
    issue = db.get(Issue, proposal.issue_id) if proposal.issue_id else None
    if repo is None:
        raise PublicActionExecutionError("repository does not exist")

    if client is None:
        user = db.get(User, repo.user_id)
        if user is None:
            raise PublicActionExecutionError("repository owner does not exist")
        client = GitHubClient.for_user(user)

    action.status = "executing"
    action.attempt_count += 1
    db.flush()

    try:
        resource_id, url = _dispatch(client, action=action, proposal=proposal, repo=repo, issue=issue)
    except httpx.TimeoutException:
        # The request may have reached GitHub; reconciliation must decide.
        action.status = "uncertain"
        action.last_error_code = "timeout"
        db.flush()
        raise PublicActionExecutionError("GitHub call timed out; outcome uncertain") from None
    except GitHubError as exc:
        # A secondary-rate-limit rejection is GitHub saying "later", not "no".
        # Burying it as terminal threw away real work (2026-08-01: 47 comments
        # lost to one burst), so it goes back on the queue instead.
        transient = exc.code in ("forbidden", "rate_limited", "upstream_5xx", "network_error")
        if transient and action.attempt_count >= settings.max_action_retries:
            # Repeated "later" is really "no" (locked thread, blocked account).
            # Retiring it keeps one dead action from spinning every sweep.
            transient = False
        action.status = "requested" if transient else "failed"
        # "github_error" alone is undiagnosable: it covers "no commits between
        # branches", "a pull request already exists" and a validation failure
        # equally. Keep GitHub's own words, redacted and bounded, or every
        # future PR failure needs a live reproduction to explain.
        detail = redact_for_storage(str(getattr(exc, "message", "") or ""))[:60]
        action.last_error_code = (f"{exc.code}:{detail}" if detail else exc.code)[:80]
        db.flush()
        _log.warning(
            "public_action_failed",
            extra={
                "public_action_id": action.id,
                "action_kind": action.action_type,
                "code": exc.code,
                "detail": detail,
            },
        )
        raise PublicActionExecutionError(f"GitHub rejected the action: {exc.code}") from exc
    except Exception as exc:
        # Local preparation failed (e.g. the branch to push no longer exists
        # because its clone was pruned). Fail THIS action closed — it must
        # never take the rest of the outbox down with it. It goes back on the
        # queue rather than to the graveyard, because the cause is usually our
        # own workspace and the next sweep rebuilds it; the retry cap stops a
        # genuinely broken action from spinning forever.
        retryable = action.attempt_count < settings.max_action_retries
        unpushable = _is_unpushable_branch(exc)
        if unpushable:
            # The commit itself is the problem (oversized blob, blocked path).
            # Retrying pushes the identical objects and fails identically,
            # while occupying the one send slot per minute. Retire it under its
            # own code so the revival sweep leaves it alone; the next run
            # builds a clean branch.
            retryable = False
        action.status = "requested" if retryable else "failed"
        action.last_error_code = (
            UNPUSHABLE_BRANCH_CODE if unpushable else f"local:{type(exc).__name__}"
        )[:80]
        db.flush()
        _log.warning(
            "public_action_failed",
            extra={"public_action_id": action.id, "action_kind": action.action_type, "code": str(exc)[:160]},
        )
        raise PublicActionExecutionError(f"local execution failed: {exc}") from exc

    action.status = "succeeded"
    action.github_resource_id = resource_id
    action.github_url = url
    action.executed_at = datetime.now(UTC)
    if action.action_type == "open_pr":
        _record_pull_request_opened(
            db, proposal=proposal, resource_id=resource_id, url=url
        )
    db.flush()
    _log.info(
        "public_action_succeeded",
        extra={"public_action_id": action.id, "action_kind": action.action_type, "url": url},
    )
    return action


def _record_pull_request_opened(
    db: Session,
    *,
    proposal: ActionProposal,
    resource_id: str,
    url: str | None,
) -> None:
    """Stamp the local PR row with the number GitHub just assigned.

    Without this the PR exists upstream but is invisible locally: the outcome
    observer skips rows with no ``upstream_pr_number``, so every maintainer
    review on our own pull request would go unseen (feedback-loop gap G1).
    """
    pr = db.get(PullRequest, proposal.pr_id) if proposal.pr_id else None
    if pr is None and proposal.issue_id is not None:
        pr = (
            db.query(PullRequest)
            .filter(
                PullRequest.repo_id == proposal.repo_id,
                PullRequest.issue_id == proposal.issue_id,
            )
            .order_by(PullRequest.id.desc())
            .first()
        )
    if pr is None:
        _log.warning("open_pr succeeded with no local PR row: proposal=%s", proposal.id)
        return
    try:
        pr.upstream_pr_number = int(resource_id)
    except (TypeError, ValueError):
        _log.warning("open_pr returned a non-numeric id: %r", resource_id)
    if url:
        pr.upstream_url = url
    pr.state = "open"
    pr.opened_at = datetime.now(UTC)


def _dispatch(
    client: GitHubClient,
    *,
    action: PublicAction,
    proposal: ActionProposal,
    repo: Repository,
    issue: Issue | None,
) -> tuple[str, str | None]:
    """Perform the single GitHub write for one outbox row."""

    payload: dict = proposal.payload or {}
    upstream_full = f"{repo.upstream_owner}/{repo.upstream_name}"

    if action.action_type == "open_pr":
        head_branch = payload.get("head")
        if not head_branch:
            raise GitHubError("payload_invalid", "open_pr payload is missing 'head'")
        # The branch is committed locally by prepare_branch but never pushed —
        # GitHub cannot open a PR from a head it has not seen. Pushing here
        # keeps every external mutation inside the one audited boundary.
        push_branch_to_fork(repo, head_branch)
        pr = client.create_pull(
            upstream_full,
            title=payload.get("title", ""),
            body=payload.get("body", ""),
            head=f"{repo.fork_owner}:{head_branch}",
            base=payload.get("base") or repo.upstream_default_branch or "main",
        )
        return str(pr.get("number", "")), pr.get("html_url")

    if action.action_type in {"ask_one_question", "reply_to_review"}:
        number = payload.get("issue_number") or (issue.github_number if issue else None)
        if number is None:
            raise GitHubError("payload_invalid", f"{action.action_type} payload is missing 'issue_number'")
        body = payload.get("body")
        if not body:
            raise GitHubError("payload_invalid", f"{action.action_type} payload is missing 'body'")
        comment = client.create_issue_comment(upstream_full, int(number), body)
        return str(comment.get("id", "")), comment.get("html_url")

    raise GitHubError("payload_invalid", f"unsupported action type {action.action_type!r}")
