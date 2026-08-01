export type Page<T> = { items: T[]; total: number; page: number; page_size: number };

export type RepoSide = {
  owner: string;
  name: string;
  url: string;
  default_branch?: string | null;
  verified?: boolean | null;
};

export type Repo = {
  id: number;
  upstream: RepoSide;
  fork: RepoSide;
  language?: string | null;
  stars?: number | null;
  health_score?: number | null;
  health_verdict?: string | null;
  current_phase: string;
  paused: boolean;
  pause_reason?: string | null;
  open_pr_count?: number | null;
  merged_pr_count?: number | null;
  merge_rate?: number | null;
  created_at: string;
  last_action_at?: string | null;
};

export type Issue = {
  id: number;
  repo_id: number;
  github_number: number;
  title?: string | null;
  labels: string[];
  github_state?: string | null;
  github_url?: string | null;
  score?: number | null;
  eligibility_verdict?: string | null;
  filter_reason?: string | null;
  reproducibility_confidence?: number | null;
  status: string;
  detected_at?: string | null;
};

export type PR = {
  id: number;
  repo_id: number;
  type?: string | null;
  issue_id?: number | null;
  no_brainer_id?: number | null;
  upstream_pr_number?: number | null;
  upstream_url?: string | null;
  title?: string | null;
  fork_branch_name?: string | null;
  files_changed_count?: number | null;
  loc_added?: number | null;
  loc_removed?: number | null;
  status?: string | null;
  opened_at?: string | null;
  buffer_until?: string | null;
  grace_until?: string | null;
  latest_traction?: {
    traction_score: number;
    verdict?: string | null;
  } | null;
};

export type Run = {
  id: number;
  kind: string;
  repo_id: number;
  issue_id?: number | null;
  no_brainer_id?: number | null;
  stage?: string | null;
  status: string;
  started_at?: string | null;
  finished_at?: string | null;
};

export type LogEvent = {
  id: number;
  ts?: string | null;
  level?: string | null;
  stage?: string | null;
  message?: string | null;
};

export type NoBrainer = {
  id: number;
  repo_id: number;
  type?: string | null;
  file?: string | null;
  summary?: string | null;
  proposed_change?: string | null;
  confidence?: number | null;
  status: string;
  pr_id?: number | null;
  detected_at?: string | null;
};

export type DiscoveryFilters = {
  languages: string[];
  min_stars: number;
  max_stars: number;
  label?: string | null;
  min_open_issues: number;
  min_total_open_issues: number;
  pushed_within_days: number;
  per_run_limit: number;
  active_cap: number;
};

export type DiscoveredRepo = {
  id: number;
  upstream_owner: string;
  upstream_name: string;
  upstream_url: string;
  language?: string | null;
  stars?: number | null;
  description?: string | null;
  open_issues_count?: number | null;
  pushed_at?: string | null;
  status: string;
  promoted_repo_id?: number | null;
  first_seen_at: string;
  last_seen_at: string;
};

export type DiscoveryRefreshResult = {
  fetched: number;
  new: number;
  updated: number;
  pool_total: number;
  query: string;
  promoted?: number;
  promotion_skipped?: number;
  active_count?: number;
};

export type SettingsOut = {
  github_pat_set: boolean;
  github_writes_enabled: boolean;
  github_username?: string | null;
  git_commit_email?: string | null;
  git_commit_name?: string | null;
  buffer_multiplier: number;
  max_concurrent_runs: number;
  min_health_score: number;
  pause_all: boolean;
  codex_binary: string;
  codex_healthy: boolean;
  operating_mode: string;
  auto_engage_after_onboarding: boolean;
  max_outstanding_comments_per_repo: number;
  max_outstanding_comments_global: number;
  comment_global_min_interval_minutes: number;
  outstanding_comment_window_hours: number;
};

export type CommentRow = {
  id: number;
  issue_id: number;
  issue_number?: number | null;
  issue_title?: string | null;
  repo_id?: number | null;
  repo_full_name?: string | null;
  kind: string;
  status?: string | null;
  drafted_text?: string | null;
  posted_text?: string | null;
  posted_url?: string | null;
  github_comment_id?: number | null;
  posted_at?: string | null;
  created_at: string;
  external_replies: number;
  human_replies: number;
  maintainer_replies: number;
  contributor_replies: number;
  mentions: number;
  good_signals: number;
  negative_signals: number;
  latest_signal?: string | null;
  latest_action_required?: string | null;
  latest_reply_at?: string | null;
  latest_reply_author?: string | null;
  latest_reply_excerpt?: string | null;
  first_human_reply_at?: string | null;
};

export type CommentsPage = {
  items: CommentRow[];
  total: number;
  page: number;
  page_size: number;
  counts_by_kind: Record<string, number>;
};

export type PulseWindowKey = "1h" | "5h" | "24h" | "7d";

export type PulseWindow = {
  key: string;
  label: string;
  comments_posted: number;
  prs_opened: number;
  prs_merged: number;
  replies_received: number;
  mentions: number;
  reviews_received: number;
  negative_signals: number;
  comments_removed: number;
  actions_failed: number;
};

export type PulseSummary = {
  generated_at: string;
  pool: {
    repos_active: number;
    issues_indexed: number;
    prs_open: number;
    repos_resting: number;
    candidates_waiting: number;
  };
  health?: {
    verdict: "healthy" | "recovering" | "stalled" | "unknown" | "error";
    checked_at: string | null;
    first_broken_link: string | null;
    actions_taken: string[];
  };
  windows: PulseWindow[];
};

export type PulseCommentState = "live" | "removed" | "failed";

export type PulseComment = {
  id: number;
  kind: string;
  repo: string;
  issue_number: number;
  issue_title: string;
  issue_url: string;
  body: string;
  url: string;
  posted_at: string;
  replies: number;
  mentions: number;
  last_reply_excerpt?: string | null;
  last_reply_author?: string | null;
  state: PulseCommentState;
};

export type PulseCommentsPage = {
  items: PulseComment[];
  next_before?: number | null;
  total: number;
};

export type OperationsHealth = {
  status: "healthy" | "degraded" | "critical";
  summary: string;
  checked_at: string;
  reasons: string[];
  worker: {
    healthy: boolean;
    last_seen_at?: string | null;
    age_seconds?: number | null;
  };
  repositories: {
    total: number;
    unpaused: number;
    paused: number;
    ready: number;
    discovery_pool: number;
    target: number;
  };
  pipeline: {
    active: number;
    active_by_kind: Record<string, number>;
    stale_active: number;
  };
  engagement: {
    usable_candidates: number;
    paused_candidates: number;
    comments_last_24h: number;
    latest_comment?: {
      id: number;
      status: string;
      posted_url?: string | null;
      posted_at?: string | null;
    } | null;
    last_sweep?: {
      at?: string;
      result?: {
        checked?: number;
        queued?: number;
        blocked_reasons?: Record<string, number>;
      };
    } | null;
  };
};

export type ResultsTotals = {
  comments_posted: number;
  first_contacts_posted: number;
  followups_posted: number;
  conversations_started: number;
  unanswered_synced: number;
  human_engaged_comments: number;
  maintainer_engaged_comments: number;
  contributor_only_comments: number;
  bot_only_comments: number;
  external_replies: number;
  human_replies: number;
  maintainer_replies: number;
  contributor_replies: number;
  bot_replies: number;
  unique_human_responders: number;
  unique_maintainers: number;
  unique_contributors: number;
  unique_bots: number;
  mentions: number;
  unique_mentioners: number;
  good_signals: number;
  negative_signals: number;
  action_required: number;
  explicit_go_ahead: number;
  engagement_rate: number;
  human_engagement_rate: number;
  maintainer_engagement_rate: number;
};

export type ResultConversation = {
  issue_id: number;
  issue_number: number;
  issue_title?: string | null;
  issue_status: string;
  repo_id: number;
  repo_full_name: string;
  first_contact_url?: string | null;
  first_contact_at?: string | null;
  external_replies: number;
  human_replies: number;
  maintainer_replies: number;
  contributor_replies: number;
  bot_replies: number;
  maintainers: string[];
  contributors: string[];
  bots: string[];
  latest_reply_at?: string | null;
  latest_reply_url?: string | null;
  latest_reply_author?: string | null;
  latest_reply_kind?: "maintainer" | "contributor" | "bot" | null;
  latest_reply_excerpt?: string | null;
  mentions: number;
  mentioners: string[];
  good_signals: number;
  negative_signals: number;
  action_required_count: number;
  outcome: string;
  latest_signal?: string | null;
  latest_signal_reason?: string | null;
  latest_action_required?: string | null;
  first_human_reply_at?: string | null;
  first_maintainer_reply_at?: string | null;
};

export type ResultsByRepo = {
  repo_id: number;
  repo_full_name: string;
  first_contacts: number;
  conversations: number;
  human_replies: number;
  maintainer_replies: number;
  contributor_replies: number;
  bot_replies: number;
  mentions: number;
  good_signals: number;
  negative_signals: number;
  action_required: number;
  unique_maintainers: number;
  unique_contributors: number;
  unique_bots: number;
  unique_mentioners: number;
  engagement_rate: number;
  good_signal_rate: number;
  prs_raised: number;
  prs_merged: number;
  latest_reply_at?: string | null;
};

export type ResultsDashboard = {
  window_days: number;
  generated_at: string;
  sync: {
    synced_first_contacts: number;
    pending_first_contacts: number;
    last_synced_at?: string | null;
  };
  totals: ResultsTotals;
  outcomes: {
    explicit_go_ahead: number;
    positive_feedback: number;
    needs_review: number;
    stop_signal: number;
    neutral_maintainer: number;
    contributor_only: number;
    bot_only: number;
    awaiting: number;
    stale: number;
    unsynced: number;
  };
  pull_requests: {
    raised: number;
    open: number;
    merged: number;
    closed: number;
    merge_rate: number;
    ready_for_pr: number;
  };
  responders: {
    maintainers: string[];
    contributors: string[];
    bots: string[];
  };
  recent: ResultConversation[];
  needs_attention: ResultConversation[];
  bot_recent: ResultConversation[];
  by_repo: ResultsByRepo[];
};
