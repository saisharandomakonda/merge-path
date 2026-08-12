"""Application settings — sourced from env, overridable via .env file.

`.env` is loaded automatically at import time so anything that imports
`app.config` (or anything that imports `app.*`) sees the keys without
the user having to export them in PowerShell.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env eagerly. Pydantic-settings will also pick it up below; this
# extra call ensures `os.environ` is populated for any code that reads it
# directly (subprocess env, log_bus, etc.) before Settings is instantiated.
_DOTENV_PATH = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(dotenv_path=_DOTENV_PATH, override=False)


class Settings(BaseSettings):
    app_name: str = "Mergepath"
    app_version: str = "0.1.0"
    app_env: str = "local"
    api_prefix: str = "/api/v1"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./data/mergepath.db"
    redis_url: str = "redis://127.0.0.1:6379/0"
    workdir: Path = Path("./workspace")

    github_token: str | None = Field(default=None, repr=False)
    # Environment-only master switch. External GitHub mutations stay disabled
    # throughout local development, replay, and shadow operation.
    github_writes_enabled: bool = False
    # Required only for state-changing operator controls. This is deliberately
    # separate from the GitHub token and never sent in a read request.
    operator_control_token: str | None = Field(default=None, repr=False)
    git_commit_name: str = "Mergepath"
    git_commit_email: str = "mergepath@local"
    encryption_key: str | None = Field(default=None, repr=False)

    # OpenAI / Codex.
    openai_api_key: str | None = Field(default=None, repr=False)
    openai_api_keys: str | None = Field(default=None, repr=False)  # comma-separated key pool
    codex_api_key: str | None = Field(default=None, repr=False)
    ai_text_provider: str = "codex"  # codex | openai
    openai_model: str = "gpt-4o-mini"
    model_pool: str = ""  # comma-separated fallback models, tried in order on limit/failure
    codex_binary: str = "codex"
    codex_text_timeout: int = 240
    codex_default_timeout: int = 600
    codex_max_loc_default: int = 400

    buffer_multiplier: float = 2.0
    buffer_min_days: int = 7
    buffer_max_days: int = 21
    grace_days: int = 5
    max_concurrent_runs: int = 8
    # G1 autonomy: how much contribution work may be in flight at once.
    max_inflight_contributions: int = 12
    max_inflight_per_repo: int = 1

    # Volume mode (owner-approved 2026-07-31, see docs/northstar/volume_plan.html):
    # trade strictness for output volume; floors that stay: no unverified claims,
    # PRs must pass validation, per-repo politeness caps, one problem per PR.
    volume_mode: bool = True
    min_engageability_confidence: float = 0.5  # pre-volume hard value: 0.7
    min_contribute_confidence: float = 0.4  # pre-volume hard value: 0.7
    # Reproduced-or-investigated but no PR path → share the evidence as one
    # short comment ending in a single question, through the full review chain.
    evidence_comments_enabled: bool = True
    # Issue eligibility: score cutoff below which an issue is parked as
    # low_score (pre-volume hard-coded value: 40).
    min_issue_score: int = 20
    # Working pool rotation: an exhausted repo rests, freeing its slot for a
    # fresh one, and comes back after the cooldown to re-check for new issues.
    pool_exhausted_cooldown_hours: int = 8
    # Only retire on an empty result we can trust — i.e. a recent rescan.
    pool_index_freshness_minutes: int = 120
    # Depth of the approved-but-unsent queue at which drafting pauses. Above
    # this the bottleneck is GitHub's send rate, not a shortage of work.
    max_unsent_backlog: int = 200
    # How long an approved action stays sendable. Must exceed the time it
    # takes the paced outbox to drain a normal backlog.
    proposal_ttl_hours: int = 36
    # A transient GitHub rejection is retried, but repeated refusal on the
    # same action means a locked thread or blocked account, not "later".
    max_action_retries: int = 5
    # Workspace janitor. A 50-repo working pool holds 50 git clones; on
    # 2026-08-01 that filled the disk and SQLite began failing every write,
    # which wedged the API. Clones are disposable (ensure_clone re-creates
    # them), so they are pruned back automatically under disk pressure.
    workspace_prune_threshold_percent: int = 72
    workspace_prune_target_percent: int = 55
    # Never-idle watchdog: when the scheduler finds no candidate anywhere and
    # nothing is in flight, rescan the stalest repos immediately instead of
    # waiting for the 6-hour cron. Per-repo floor between such rescans:
    supply_rescan_min_interval_minutes: int = 45
    # Patch size guardrails and reviewer scope budget.
    max_patch_files: int = 15
    review_scope_max_files: int = 15
    review_scope_max_loc: int = 400
    # Daily action caps. Owner directive 2026-07-31: no global throttle —
    # volume is the goal. The per-repo values are a spread, not a brake: they
    # never reduce total output across the pool, they only stop any single
    # maintainer's repo from absorbing a burst (GitHub abuse-flag shield).
    daily_comment_cap: int = 1000
    daily_pr_cap: int = 1000
    per_repo_daily_comment_cap: int = 25
    per_repo_daily_pr_cap: int = 10
    # Post-restriction ramp: GitHub restricted the account on 2026-08-07 after
    # ~900 comments and ~190 PRs in a week. For this many days after access
    # recovers, the outbox holds to the recovery caps below regardless of the
    # normal caps, so reinstatement is not immediately re-flagged. 0 disables.
    recovery_ramp_days: int = 14
    recovery_daily_comment_cap: int = 20
    recovery_daily_pr_cap: int = 3

    # Paced mode (owner-approved 2026-08-12, see docs/northstar/paced_plan.html).
    # Volume mode optimised for throughput and got the account restricted. Paced
    # mode inverts that: a small curated cohort, hard daily ceilings, and a
    # minimum interval between sends. The interval is a rate-safety floor —
    # GitHub's secondary limits trip on burst, not on total — and a courtesy one:
    # ten repositories should not each wake up to a wall of our notifications.
    paced_mode: bool = False
    paced_daily_comment_cap: int = 100
    paced_daily_pr_cap: int = 10
    paced_comment_min_gap_minutes: int = 20
    paced_pr_min_gap_minutes: int = 120
    # The curated cohort: how many repositories we work at once, and how long a
    # cohort is held before re-selection. A week is long enough to answer a
    # maintainer, land a review round, and see whether they engage at all.
    paced_cohort_size: int = 10
    paced_cohort_tenure_days: int = 7
    # Working-pool horizon. Queue only what one day can actually send; anything
    # deeper is memory spent on work that will expire before its turn.
    paced_queue_horizon_hours: int = 24
    # F1: the outbox executor sweep (Q7). Off = proposals queue but never send.
    action_executor_enabled: bool = True
    min_health_score: int = 40

    # Legacy comment-first settings retained for historical replay. New local
    # installations do not enqueue or publish first-contact work.
    engagement_response_days: int = 10
    engagement_nudge_days: int = 5
    # Aggressive-but-bounded comment cadence. "Outstanding" = posted but no
    # maintainer response yet (status=commented), plus engagement runs in flight.
    max_outstanding_comments_per_repo: int = 2
    max_outstanding_comments_global: int = 100
    comment_global_min_interval_minutes: int = 5
    outstanding_comment_window_hours: int = 6
    stale_engagement_run_hours: int = 6
    stale_pipeline_run_hours: int = 2
    stale_pending_run_hours: int = 2
    promotion_batch_size: int = 5
    onboarding_recovery_batch_size: int = 3
    # Volume mode: fresh issues are the machine's food supply. A once-daily
    # rescan starves it for ~20h/day once the backlog is digested.
    repo_rescan_batch_size: int = 10
    repo_rescan_interval_hours: int = 6
    worker_heartbeat_stale_seconds: int = 300
    # When True, both onboarding (kickoff_engagement stage) AND the periodic
    # auto_kickoff_engagement cron queue engagement (first-contact comment) runs
    # for eligible issues. Posts to real GitHub. Blast radius is bounded by the
    # outstanding-comments caps above + the LLM engageability gate (>=0.7).
    auto_engage_after_onboarding: bool = False

    # Discussion engager: auto-reply to other contributors' comments on issues
    # we're already in (status commented / engaged). Strict caps below.
    discussion_engager_enabled: bool = False
    discussion_max_per_day: int = 5
    discussion_min_days_between_replies_per_issue: int = 7
    discussion_window_days: int = 7  # only react to comments newer than this
    results_sync_batch_size: int = 40
    # M4: a maintainer invitation or review request must be fulfilled from
    # current evidence or escalated to the operator within this local SLA.
    follow_through_sla_hours: int = 24

    seed_user_email: str = "local@mergepath"
    seed_user_name: str = "Local User"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # ``model_pool`` is a real setting name, not a pydantic model attribute.
        protected_namespaces=(),
    )

    @property
    def repos_dir(self) -> Path:
        return self.workdir / "repos"

    @property
    def effective_codex_api_key(self) -> str | None:
        """Codex CLI builds vary on which env var they read; fall back to OpenAI key."""
        return self.codex_api_key or self.openai_api_key


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
