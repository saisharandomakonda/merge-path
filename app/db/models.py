"""ORM models — mirrors data/DATA_MODEL.md with SQLite adaptations.

Postgres-isms swapped per DECISIONS.md:
  - JSONB / TEXT[] -> SQLAlchemy JSON (TEXT)
  - BIGSERIAL    -> Integer primary key (autoincrement)
  - ENUM         -> String + CheckConstraint
  - advisory locks -> Redis locks (in services layer)
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    github_pat_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    github_username: Mapped[str | None] = mapped_column(String(80))
    git_commit_email: Mapped[str | None] = mapped_column(String(255))
    git_commit_name: Mapped[str | None] = mapped_column(String(120))


class Repository(Base, TimestampMixin):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("user_id", "upstream_owner", "upstream_name", name="uq_repo_user_upstream"),
        Index("ix_repositories_user", "user_id"),
        Index("ix_repositories_health_verdict", "health_verdict"),
        Index("ix_repositories_phase", "current_phase"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    upstream_url: Mapped[str] = mapped_column(Text, nullable=False)
    upstream_owner: Mapped[str] = mapped_column(String(120), nullable=False)
    upstream_name: Mapped[str] = mapped_column(String(120), nullable=False)
    upstream_default_branch: Mapped[str] = mapped_column(String(120), default="main")

    fork_url: Mapped[str] = mapped_column(Text, nullable=False)
    fork_owner: Mapped[str] = mapped_column(String(120), nullable=False)
    fork_name: Mapped[str] = mapped_column(String(120), nullable=False)
    fork_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    language: Mapped[str | None] = mapped_column(String(40))
    stars: Mapped[int | None] = mapped_column(Integer)

    health_score: Mapped[int | None] = mapped_column(Integer)
    health_verdict: Mapped[str | None] = mapped_column(String(16))

    current_phase: Mapped[str] = mapped_column(String(24), default="A_initial")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_reason: Mapped[str | None] = mapped_column(Text)

    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    health_signals = relationship(
        "RepositoryHealthSignal", cascade="all, delete-orphan", back_populates="repo"
    )
    profile = relationship(
        "RepositoryProfile", uselist=False, cascade="all, delete-orphan", back_populates="repo"
    )
    scan = relationship(
        "RepositoryScan", uselist=False, cascade="all, delete-orphan", back_populates="repo"
    )
    pr_patterns = relationship(
        "RepositoryPRPatterns", uselist=False, cascade="all, delete-orphan", back_populates="repo"
    )
    understanding = relationship(
        "RepositoryUnderstanding", uselist=False, cascade="all, delete-orphan", back_populates="repo"
    )
    strategy = relationship("RepoStrategy", uselist=False, cascade="all, delete-orphan", back_populates="repo")


class RepositoryHealthSignal(Base):
    __tablename__ = "repository_health_signals"
    __table_args__ = (Index("ix_health_repo_time", "repo_id", "fetched_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))

    last_commit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    open_pr_count: Mapped[int | None] = mapped_column(Integer)
    merged_pr_count_30d: Mapped[int | None] = mapped_column(Integer)
    median_review_hours: Mapped[float | None] = mapped_column(Numeric(10, 2))
    maintainer_response_rate: Mapped[float | None] = mapped_column(Numeric(5, 4))
    release_count_180d: Mapped[int | None] = mapped_column(Integer)
    ci_pass_rate: Mapped[float | None] = mapped_column(Numeric(5, 4))
    active_contributors_90d: Mapped[int | None] = mapped_column(Integer)
    external_merge_rate: Mapped[float | None] = mapped_column(Numeric(5, 4))

    alive_score: Mapped[int | None] = mapped_column(Integer)
    raw: Mapped[dict | None] = mapped_column(JSON)

    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    repo = relationship("Repository", back_populates="health_signals")


class RepositoryProfile(Base):
    __tablename__ = "repository_profile"

    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    summary: Mapped[str | None] = mapped_column(Text)
    run_commands: Mapped[list[str] | None] = mapped_column(JSON)
    test_commands: Mapped[list[str] | None] = mapped_column(JSON)
    build_commands: Mapped[list[str] | None] = mapped_column(JSON)
    lint_commands: Mapped[list[str] | None] = mapped_column(JSON)
    install_commands: Mapped[list[str] | None] = mapped_column(JSON)
    prerequisites: Mapped[list[str] | None] = mapped_column(JSON)
    tech_stack: Mapped[list[str] | None] = mapped_column(JSON)
    primary_language: Mapped[str | None] = mapped_column(String(40))
    contributing_rules: Mapped[str | None] = mapped_column(Text)
    raw_readme: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    repo = relationship("Repository", back_populates="profile")


class RepositoryScan(Base):
    __tablename__ = "repository_scan"

    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    file_tree: Mapped[dict | None] = mapped_column(JSON)
    entrypoints: Mapped[list[str] | None] = mapped_column(JSON)
    test_files: Mapped[list[str] | None] = mapped_column(JSON)
    config_files: Mapped[list[str] | None] = mapped_column(JSON)
    source_dirs: Mapped[list[str] | None] = mapped_column(JSON)
    total_files: Mapped[int | None] = mapped_column(Integer)
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    repo = relationship("Repository", back_populates="scan")


class RepositoryPRPatterns(Base):
    __tablename__ = "repository_pr_patterns"

    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    sample_size: Mapped[int | None] = mapped_column(Integer)
    avg_files_changed: Mapped[float | None] = mapped_column(Numeric(8, 2))
    avg_loc_changed: Mapped[float | None] = mapped_column(Numeric(10, 2))
    pct_with_tests: Mapped[float | None] = mapped_column(Numeric(5, 4))
    pct_with_docs: Mapped[float | None] = mapped_column(Numeric(5, 4))
    common_labels: Mapped[list[str] | None] = mapped_column(JSON)
    title_pattern: Mapped[str | None] = mapped_column(String(80))
    median_review_hours: Mapped[float | None] = mapped_column(Numeric(10, 2))
    sample_pr_numbers: Mapped[list[int] | None] = mapped_column(JSON)
    test_required: Mapped[bool | None] = mapped_column(Boolean)
    docs_required: Mapped[bool | None] = mapped_column(Boolean)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    repo = relationship("Repository", back_populates="pr_patterns")


class RepositoryUnderstanding(Base):
    __tablename__ = "repository_understanding"

    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    structured: Mapped[dict | None] = mapped_column(JSON)
    markdown_summary: Mapped[str | None] = mapped_column(Text)
    source_manifest: Mapped[dict | None] = mapped_column(JSON)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    repo = relationship("Repository", back_populates="understanding")


class RepoPlaybookVersion(Base):
    """Immutable repository policy and convention snapshot."""

    __tablename__ = "repo_playbook_versions"
    __table_args__ = (
        UniqueConstraint("repo_id", "version", name="uq_repo_playbook_version"),
        Index("ix_repo_playbook_status", "repo_id", "status"),
        CheckConstraint(
            "status in ('candidate','active','retired')",
            name="ck_repo_playbook_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hard_rules: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    commands: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    pr_conventions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    voice_profile: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="candidate", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PolicyVersion(Base):
    """Versioned global behavior policy with immutable content."""

    __tablename__ = "policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_type", "version", name="uq_policy_type_version"),
        UniqueConstraint("content_hash", name="uq_policy_content_hash"),
        Index("ix_policy_type_status", "policy_type", "status"),
        CheckConstraint(
            "policy_type in ('selection','action','style','follow_through')",
            name="ck_policy_type",
        ),
        CheckConstraint(
            "status in ('candidate','shadow','canary','active','rolled_back','retired')",
            name="ck_policy_status",
        ),
        CheckConstraint("created_by in ('human','learner')", name="ck_policy_created_by"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="SET NULL")
    )
    policy_type: Mapped[str] = mapped_column(String(24), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="candidate", nullable=False)
    created_by: Mapped[str] = mapped_column(String(16), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvidenceBundle(Base):
    """Append-only, content-addressed proof for one proposed action."""

    __tablename__ = "evidence_bundles"
    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_evidence_content_hash"),
        Index("ix_evidence_repo_created", "repo_id", "created_at"),
        Index("ix_evidence_issue_created", "issue_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("pipeline_runs.id", ondelete="SET NULL")
    )
    upstream_commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    issue_snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    thread_snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    repo_playbook_version_id: Mapped[int] = mapped_column(
        ForeignKey("repo_playbook_versions.id", ondelete="RESTRICT"), nullable=False
    )
    reproduction: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    diagnosis: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    validation_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    diff_hash: Mapped[str | None] = mapped_column(String(64))
    files_changed: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    loc_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    loc_removed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_manifest: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ActionProposal(Base):
    """One exact external action draft or an explicit silent skip."""

    __tablename__ = "action_proposals"
    __table_args__ = (
        Index("ix_proposal_status_risk_created", "status", "risk_tier", "created_at"),
        Index("ix_proposal_repo_status", "repo_id", "status"),
        CheckConstraint(
            "action_type in ('open_pr','ask_one_question','reply_to_review','silent_skip')",
            name="ck_proposal_action_type",
        ),
        CheckConstraint(
            "risk_tier in ('low','medium','high','prohibited')",
            name="ck_proposal_risk_tier",
        ),
        CheckConstraint(
            "status in ('draft','reviewing','allowed','human_review','blocked','queued','executed','invalidated')",
            name="ck_proposal_status",
        ),
        CheckConstraint(
            "(action_type = 'silent_skip' and evidence_bundle_id is null and policy_version_id is null) "
            "or (action_type != 'silent_skip' and evidence_bundle_id is not null "
            "and policy_version_id is not null)",
            name="ck_proposal_external_context",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    pr_id: Mapped[int | None] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="SET NULL")
    )
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("pipeline_runs.id", ondelete="SET NULL")
    )
    action_type: Mapped[str] = mapped_column(String(24), nullable=False)
    evidence_bundle_id: Mapped[int | None] = mapped_column(
        ForeignKey("evidence_bundles.id", ondelete="RESTRICT")
    )
    policy_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT")
    )
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    invalidated_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewDecision(Base):
    """Append-only verdict bound to exact proposal and evidence hashes."""

    __tablename__ = "review_decisions"
    __table_args__ = (
        Index("ix_review_proposal_type_created", "proposal_id", "reviewer_type", "created_at"),
        CheckConstraint(
            "verdict in ('allow','human_review','block')",
            name="ck_review_verdict",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("action_proposals.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reviewer_version: Mapped[str] = mapped_column(String(40), nullable=False)
    proposal_payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_content_hash: Mapped[str | None] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    findings: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_hard_gate: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class OperatorControlAudit(Base):
    """Append-only record for an authenticated local operator decision."""

    __tablename__ = "operator_control_audits"
    __table_args__ = (
        Index("ix_operator_audit_created", "created_at"),
        Index("ix_operator_audit_proposal", "proposal_id", "created_at"),
        Index("ix_operator_audit_repo", "repo_id", "created_at"),
        CheckConstraint(
            "action in ('approve','reject','pause','resume')",
            name="ck_operator_audit_action",
        ),
        CheckConstraint(
            "(proposal_id is not null and repo_id is null) "
            "or (proposal_id is null and repo_id is not null)",
            name="ck_operator_audit_target",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    proposal_id: Mapped[int | None] = mapped_column(
        ForeignKey("action_proposals.id", ondelete="RESTRICT")
    )
    repo_id: Mapped[int | None] = mapped_column(
        ForeignKey("repositories.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    previous_state: Mapped[str | None] = mapped_column(String(24))
    resulting_state: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PublicAction(Base):
    """Transactional outbox row and eventual execution receipt."""

    __tablename__ = "public_actions"
    __table_args__ = (
        UniqueConstraint("proposal_id", name="uq_public_action_proposal"),
        UniqueConstraint("idempotency_key", name="uq_public_action_idempotency"),
        Index("ix_public_action_status_requested", "status", "requested_at"),
        CheckConstraint(
            "action_type in ('open_pr','ask_one_question','reply_to_review')",
            name="ck_public_action_type",
        ),
        CheckConstraint(
            "status in ('requested','executing','succeeded','uncertain','failed','cancelled')",
            name="ck_public_action_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("action_proposals.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    action_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="requested", nullable=False)
    github_resource_id: Mapped[str | None] = mapped_column(String(120))
    github_url: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    policy_version_id: Mapped[int] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT"), nullable=False
    )
    evidence_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContributionRule(Base):
    __tablename__ = "contribution_rules"
    __table_args__ = (
        Index("ix_contrib_rules_lookup", "scope", "repo_id", "issue_id", "active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(8), nullable=False)
    repo_id: Mapped[int | None] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"))
    rule_type: Mapped[str | None] = mapped_column(String(40))
    rule_text: Mapped[str | None] = mapped_column(Text)
    rule_value: Mapped[dict | None] = mapped_column(JSON)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class NoBrainerOpportunity(Base):
    __tablename__ = "no_brainer_opportunities"
    __table_args__ = (Index("ix_nobrainer_repo_status", "repo_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    type: Mapped[str | None] = mapped_column(String(40))
    file: Mapped[str | None] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)
    proposed_change: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    status: Mapped[str] = mapped_column(String(20), default="detected")
    pr_id: Mapped[int | None] = mapped_column(ForeignKey("pull_requests.id"))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (
        UniqueConstraint("repo_id", "github_number", name="uq_issue_repo_number"),
        Index("ix_issues_repo_status", "repo_id", "status"),
        Index("ix_issues_score", "score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    github_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    labels: Mapped[list[str] | None] = mapped_column(JSON)
    github_state: Mapped[str | None] = mapped_column(String(10))
    github_url: Mapped[str | None] = mapped_column(Text)

    score: Mapped[int | None] = mapped_column(Integer)
    score_breakdown: Mapped[dict | None] = mapped_column(JSON)
    eligibility_verdict: Mapped[str | None] = mapped_column(String(20))
    filter_reason: Mapped[str | None] = mapped_column(Text)

    reproducibility_confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    reproduction_log: Mapped[str | None] = mapped_column(Text)
    repro_checks: Mapped[dict | None] = mapped_column(JSON)

    status: Mapped[str] = mapped_column(String(20), default="detected")
    abandon_reason: Mapped[str | None] = mapped_column(Text)

    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class FixPlan(Base):
    __tablename__ = "fix_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"))
    root_cause: Mapped[str | None] = mapped_column(Text)
    target_files: Mapped[list[str] | None] = mapped_column(JSON)
    target_functions: Mapped[list[str] | None] = mapped_column(JSON)
    approach: Mapped[str | None] = mapped_column(Text)
    tests_to_add: Mapped[list[str] | None] = mapped_column(JSON)
    risk_notes: Mapped[str | None] = mapped_column(Text)
    raw_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Patch(Base):
    __tablename__ = "patches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"), nullable=True)
    no_brainer_id: Mapped[int | None] = mapped_column(ForeignKey("no_brainer_opportunities.id"), nullable=True)
    fix_plan_id: Mapped[int | None] = mapped_column(ForeignKey("fix_plans.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    diff_text: Mapped[str | None] = mapped_column(Text)
    files_modified: Mapped[list[str] | None] = mapped_column(JSON)
    files_added: Mapped[list[str] | None] = mapped_column(JSON)
    files_deleted: Mapped[list[str] | None] = mapped_column(JSON)
    loc_added: Mapped[int | None] = mapped_column(Integer)
    loc_removed: Mapped[int | None] = mapped_column(Integer)
    codex_stdout: Mapped[str | None] = mapped_column(Text)
    codex_stderr: Mapped[str | None] = mapped_column(Text)
    codex_exit_code: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(8, 2))
    status: Mapped[str | None] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_validation_patch", "patch_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patch_id: Mapped[int] = mapped_column(ForeignKey("patches.id", ondelete="CASCADE"))
    command: Mapped[str | None] = mapped_column(String(40))
    command_text: Mapped[str | None] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    stdout: Mapped[str | None] = mapped_column(Text)
    stderr: Mapped[str | None] = mapped_column(Text)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(8, 2))
    passed: Mapped[bool | None] = mapped_column(Boolean)
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IssueComment(Base):
    __tablename__ = "issue_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20), default="pr_precursor", nullable=False)
    drafted_text: Mapped[str | None] = mapped_column(Text)
    posted_text: Mapped[str | None] = mapped_column(Text)
    posted_url: Mapped[str | None] = mapped_column(Text)
    github_comment_id: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    status: Mapped[str | None] = mapped_column(String(20))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IssueEngagementSnapshot(Base):
    """Latest external response totals for one first-contacted issue."""

    __tablename__ = "issue_engagement_snapshots"
    __table_args__ = (
        Index("ix_issue_engagement_snapshots_synced", "synced_at"),
        Index("ix_issue_engagement_snapshots_latest_reply", "latest_reply_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(
        ForeignKey("issues.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    first_contact_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    external_reply_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    human_reply_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    maintainer_reply_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    contributor_reply_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bot_reply_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    maintainer_logins: Mapped[list[str] | None] = mapped_column(JSON)
    contributor_logins: Mapped[list[str] | None] = mapped_column(JSON)
    bot_logins: Mapped[list[str] | None] = mapped_column(JSON)
    mention_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mentioner_logins: Mapped[list[str] | None] = mapped_column(JSON)
    good_signal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    negative_signal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    action_required_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_human_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_maintainer_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latest_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latest_reply_url: Mapped[str | None] = mapped_column(Text)
    latest_reply_author: Mapped[str | None] = mapped_column(String(120))
    latest_reply_association: Mapped[str | None] = mapped_column(String(32))
    latest_reply_kind: Mapped[str | None] = mapped_column(String(16))
    latest_reply_excerpt: Mapped[str | None] = mapped_column(Text)
    latest_signal: Mapped[str | None] = mapped_column(String(32))
    latest_signal_reason: Mapped[str | None] = mapped_column(String(120))
    latest_action_required: Mapped[str | None] = mapped_column(String(24))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IssueEngagementReply(Base):
    """Auditable classification of one external GitHub issue reply."""

    __tablename__ = "issue_engagement_replies"
    __table_args__ = (
        UniqueConstraint("issue_id", "github_comment_id", name="uq_engagement_reply_issue_comment"),
        Index("ix_engagement_reply_issue_time", "issue_id", "github_created_at"),
        Index("ix_engagement_reply_signal_current", "signal", "is_current"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(
        ForeignKey("issues.id", ondelete="CASCADE"), nullable=False
    )
    github_comment_id: Mapped[int] = mapped_column(Integer, nullable=False)
    github_url: Mapped[str | None] = mapped_column(Text)
    author_login: Mapped[str | None] = mapped_column(String(120))
    author_association: Mapped[str | None] = mapped_column(String(32))
    responder_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    body_excerpt: Mapped[str | None] = mapped_column(Text)
    github_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mentions_us: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    signal: Mapped[str] = mapped_column(String(32), nullable=False)
    signal_reason: Mapped[str | None] = mapped_column(String(120))
    action_required: Mapped[str] = mapped_column(String(24), default="none", nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(24), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ObservedEvent(Base):
    """An append-only, redacted fact observed from GitHub or the local pipeline.

    ``external_id`` identifies an immutable revision. ``subject_external_id``
    groups revisions of the same GitHub resource so a later edit can make an
    older fact non-current without overwriting the original payload.
    """

    __tablename__ = "observed_events"
    __table_args__ = (
        UniqueConstraint("source", "event_type", "external_id", name="uq_observed_event_identity"),
        Index("ix_observed_event_repo_time", "repo_id", "occurred_at"),
        Index("ix_observed_event_subject_current", "subject_external_id", "is_current"),
        Index("ix_observed_event_type_current", "event_type", "is_current"),
        CheckConstraint("source in ('github', 'pipeline')", name="ck_observed_event_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_external_id: Mapped[str] = mapped_column(String(160), nullable=False)
    repo_id: Mapped[int | None] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    pr_id: Mapped[int | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"))
    public_action_id: Mapped[int | None] = mapped_column(
        ForeignKey("public_actions.id", ondelete="SET NULL")
    )
    raw_payload_redacted: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class OutcomeLabel(Base):
    """A versioned interpretation of exactly one immutable observed fact."""

    __tablename__ = "outcome_labels"
    __table_args__ = (
        UniqueConstraint(
            "observed_event_id", "taxonomy_version", "classifier_version",
            name="uq_outcome_label_revision",
        ),
        Index("ix_outcome_label_kind_created", "label", "created_at"),
        Index("ix_outcome_label_action", "action_required", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    observed_event_id: Mapped[int] = mapped_column(
        ForeignKey("observed_events.id", ondelete="RESTRICT"), nullable=False
    )
    taxonomy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(48), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    action_required: Mapped[str] = mapped_column(String(24), default="none", nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(5, 4), default=1.0, nullable=False)
    human_override: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overridden_by: Mapped[str | None] = mapped_column(String(120))
    overridden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class FollowThroughTask(Base):
    """Current local SLA state derived from an invitation or review request."""

    __tablename__ = "follow_through_tasks"
    __table_args__ = (
        UniqueConstraint("source_event_id", "action_type", name="uq_follow_through_source_action"),
        Index("ix_follow_through_status_due", "status", "due_at"),
        Index("ix_follow_through_repo_status", "repo_id", "status"),
        CheckConstraint(
            "action_type in ('open_pr', 'reply_to_review', 'pause_repo')",
            name="ck_follow_through_action",
        ),
        CheckConstraint(
            "status in ('pending', 'fulfilled', 'escalated')",
            name="ck_follow_through_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_event_id: Mapped[int] = mapped_column(
        ForeignKey("observed_events.id", ondelete="RESTRICT"), nullable=False
    )
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))
    pr_id: Mapped[int | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"))
    action_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IssueInvestigation(Base):
    __tablename__ = "issue_investigations"
    __table_args__ = (Index("ix_issue_investigations_issue_time", "issue_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="SET NULL"))
    structured: Mapped[dict | None] = mapped_column(JSON)
    markdown_summary: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    source_manifest: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PullRequest(Base):
    __tablename__ = "pull_requests"
    __table_args__ = (
        Index("ix_pr_repo_status", "repo_id", "status"),
        Index("ix_pr_buffer", "buffer_until"),
        Index("ix_pr_opened", "opened_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"))
    no_brainer_id: Mapped[int | None] = mapped_column(ForeignKey("no_brainer_opportunities.id"))
    patch_id: Mapped[int | None] = mapped_column(ForeignKey("patches.id"))

    type: Mapped[str | None] = mapped_column(String(20))
    upstream_pr_number: Mapped[int | None] = mapped_column(Integer)
    upstream_url: Mapped[str | None] = mapped_column(Text)
    fork_branch_name: Mapped[str | None] = mapped_column(String(200))
    fork_branch_sha: Mapped[str | None] = mapped_column(String(40))
    upstream_base_branch: Mapped[str | None] = mapped_column(String(120))

    title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    files_changed_count: Mapped[int | None] = mapped_column(Integer)
    loc_added: Mapped[int | None] = mapped_column(Integer)
    loc_removed: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[str | None] = mapped_column(String(20))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    buffer_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class PRTraction(Base):
    __tablename__ = "pr_traction"
    __table_args__ = (Index("ix_traction_pr_time", "pr_id", "scored_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pr_id: Mapped[int] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"))
    comments_count: Mapped[int] = mapped_column(Integer, default=0)
    maintainer_engaged: Mapped[bool] = mapped_column(Boolean, default=False)
    reactions_count: Mapped[int] = mapped_column(Integer, default=0)
    changes_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    traction_score: Mapped[int] = mapped_column(Integer, default=0)
    verdict: Mapped[str | None] = mapped_column(String(12))
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RepoStrategy(Base):
    __tablename__ = "repo_strategy"
    __table_args__ = (UniqueConstraint("repo_id", name="uq_strategy_repo"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    current_verdict: Mapped[str | None] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(Text)
    next_action: Mapped[str | None] = mapped_column(String(40))
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history: Mapped[list[dict] | None] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    repo = relationship("Repository", back_populates="strategy")


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending','running','paused','succeeded','failed','abandoned','cancelled')",
            name="ck_run_status",
        ),
        Index("ix_run_repo_status", "repo_id", "status"),
        Index("ix_run_status_time", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"))
    no_brainer_id: Mapped[int | None] = mapped_column(ForeignKey("no_brainer_opportunities.id"))

    kind: Mapped[str] = mapped_column(String(20))  # onboarding | issue_fix | no_brainer_fix | rescan
    stage: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    decision_path: Mapped[str | None] = mapped_column(String(24))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decision_context: Mapped[dict | None] = mapped_column(JSON)

    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    abandon_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dead_lettered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class LogEvent(Base):
    __tablename__ = "log_events"
    __table_args__ = (Index("ix_logs_run_time", "run_id", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    level: Mapped[str | None] = mapped_column(String(8))
    stage: Mapped[str | None] = mapped_column(String(40))
    message: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict | None] = mapped_column(JSON)


class SettingKV(Base):
    __tablename__ = "settings_kv"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class DiscoveredRepository(Base):
    """Pool of repos auto-fetched from GitHub Search.

    A row here is a candidate. Promotion creates a Repository row (which
    requires a fork). Until promoted, the entry sits in the pool.
    """

    __tablename__ = "discovered_repositories"
    __table_args__ = (
        UniqueConstraint("user_id", "upstream_owner", "upstream_name", name="uq_discovered_user_upstream"),
        Index("ix_discovered_user_status", "user_id", "status"),
        Index("ix_discovered_score", "stars"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    upstream_owner: Mapped[str] = mapped_column(String(120), nullable=False)
    upstream_name: Mapped[str] = mapped_column(String(120), nullable=False)
    upstream_url: Mapped[str] = mapped_column(Text, nullable=False)

    language: Mapped[str | None] = mapped_column(String(40))
    stars: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    open_issues_count: Mapped[int | None] = mapped_column(Integer)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[str] = mapped_column(String(16), default="pool", nullable=False)
    promoted_repo_id: Mapped[int | None] = mapped_column(ForeignKey("repositories.id", ondelete="SET NULL"))

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


def _reject_immutable_ledger_change(_mapper, _connection, target) -> None:
    raise RuntimeError(f"{type(target).__name__} records are append-only")


for _immutable_model in (EvidenceBundle, ReviewDecision, OperatorControlAudit):
    event.listen(_immutable_model, "before_update", _reject_immutable_ledger_change)
    event.listen(_immutable_model, "before_delete", _reject_immutable_ledger_change)


def _reject_observed_fact_rewrite(_mapper, _connection, target) -> None:
    """Permit reconciliation metadata, never a rewrite of the observed fact."""

    changed = {attribute.key for attribute in inspect(target).attrs if attribute.history.has_changes()}
    if not changed.issubset({"is_current", "last_seen_at"}):
        raise RuntimeError("ObservedEvent facts are append-only")


event.listen(ObservedEvent, "before_update", _reject_observed_fact_rewrite)
event.listen(ObservedEvent, "before_delete", _reject_immutable_ledger_change)
event.listen(OutcomeLabel, "before_update", _reject_immutable_ledger_change)
event.listen(OutcomeLabel, "before_delete", _reject_immutable_ledger_change)
