"""Typed contracts for the evidence and public-action ledger."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ActionType = Literal["open_pr", "ask_one_question", "reply_to_review", "silent_skip"]
RiskTier = Literal["low", "medium", "high", "prohibited"]
ReviewVerdict = Literal["allow", "human_review", "block"]


class EvidenceBundleDraft(BaseModel):
    """Untrusted evidence input; verification is derived, never supplied."""

    model_config = ConfigDict(extra="forbid")

    repo_id: int
    issue_id: int | None = None
    run_id: int | None = None
    upstream_commit_sha: str
    issue_snapshot_hash: str | None = None
    thread_snapshot_hash: str | None = None
    repo_playbook_version_id: int
    reproduction: dict[str, Any] = Field(default_factory=dict)
    diagnosis: dict[str, Any] = Field(default_factory=dict)
    validation_summary: dict[str, Any] = Field(default_factory=dict)
    diff_hash: str | None = None
    files_changed: list[str] = Field(default_factory=list)
    loc_added: int = Field(default=0, ge=0)
    loc_removed: int = Field(default=0, ge=0)
    source_manifest: dict[str, Any]


class ProposalDraft(BaseModel):
    """Exact proposed public payload before independent review."""

    model_config = ConfigDict(extra="forbid")

    repo_id: int
    issue_id: int | None = None
    pr_id: int | None = None
    run_id: int | None = None
    action_type: ActionType
    evidence_bundle_id: int | None = None
    policy_version_id: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    risk_tier: RiskTier
    expires_at: datetime | None = None


class ProposalFreshness(BaseModel):
    """Current external state read immediately before queueing."""

    model_config = ConfigDict(extra="forbid")

    upstream_commit_sha: str
    issue_snapshot_hash: str | None = None
    thread_snapshot_hash: str | None = None
    repo_playbook_version_id: int


class ReviewDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_type: str
    reviewer_version: str
    verdict: ReviewVerdict
    reason_codes: list[str] = Field(default_factory=list)
    findings: dict[str, Any] = Field(default_factory=dict)
    is_hard_gate: bool = True


class OperatorControlRequest(BaseModel):
    """Human justification for a state-changing operator control action."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)
