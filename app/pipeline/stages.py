"""Stage names + per-stage hard timeouts."""

from __future__ import annotations

# Onboarding pipeline ordering
ONBOARDING_STAGES = [
    "fetch_metadata",
    "score_health",
    "fetch_profile",
    "build_code_map",
    "analyze_pr_patterns",
    "scan_no_brainers",
    "detect_issues",
    "build_repo_understanding",
    "kickoff_engagement",
    "done",
]

# Contribution-first pipeline ordering.  A run selects one path after
# investigation; only `contribute` can reach patch preparation.
CONTRIBUTION_STAGES = [
    "preflight",
    "reproduce",
    "investigate_issue",
    "decide_contribution_path",
    "plan_fix",
    "generate_patch",
    "validate",
    "guardrail",
    "prepare_branch",
    "draft_proposal",
    "independent_review",
    "done",
]

# Legacy API name retained only for existing clients; it has the exact same
# non-commenting stages as a contribution run.
ENGAGEMENT_STAGES = CONTRIBUTION_STAGES

# Issue-fix pipeline ordering
ISSUE_FIX_STAGES = [
    "reproduce",
    "plan_fix",
    "generate_patch",
    "validate",
    "guardrail",
    "push_branch",
    "post_comment",
    "open_pr",
    "schedule_traction",
    "done",
]

# No-brainer fix pipeline (simpler: skip plan/validate)
NO_BRAINER_STAGES = [
    "prepare",
    "generate_patch",
    "guardrail",
    "push_branch",
    "open_pr",
    "schedule_traction",
    "done",
]

STAGE_TIMEOUTS_SECONDS: dict[str, int] = {
    "fetch_metadata": 30,
    "score_health": 60,
    "fetch_profile": 60,
    "build_code_map": 120,
    "analyze_pr_patterns": 180,
    "scan_no_brainers": 120,
    "detect_issues": 180,
    "build_repo_understanding": 60,
    "kickoff_engagement": 30,
    "reproduce": 600,
    "preflight": 30,
    "investigate_issue": 90,
    "decide_contribution_path": 15,
    "first_comment": 30,
    "mark_commented": 5,
    "plan_fix": 300,
    "generate_patch": 600,
    "validate": 900,
    "guardrail": 30,
    "push_branch": 60,
    "post_comment": 30,
    "open_pr": 30,
    "schedule_traction": 5,
    "prepare": 30,
    "prepare_branch": 60,
    "draft_proposal": 60,
    "independent_review": 30,
}
