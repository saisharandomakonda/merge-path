"""Translate raw `log_events` into a friendly live commentary.

The /live SSE endpoint subscribes to `live:global` (every log event the
workers emit is also republished there) and pipes each event through
`narrate()`. Internal/noisy events return `None` and get filtered out;
key beats return a friendly text + a small category icon for the UI.

This is purely a presentation layer — no DB writes. If the narrator misses
an event type, it falls back to a generic one-liner so nothing's lost.
"""

from __future__ import annotations

import re
from typing import Any

from app.db.models import Issue, PipelineRun, Repository
from app.db.session import session_scope

# Category → icon (kept tiny, used as a header glyph in the UI)
CATEGORIES = {
    "search": "🔎",
    "fetch": "📥",
    "health": "💯",
    "profile": "📋",
    "code": "🗂",
    "patterns": "🧭",
    "nobrainer": "✨",
    "issue": "🎯",
    "repro": "🔬",
    "comment": "💬",
    "post": "📨",
    "wait": "🕒",
    "fix": "🛠",
    "validate": "🧪",
    "pr": "🚀",
    "traction": "📈",
    "warn": "⚠️",
    "done": "✅",
    "info": "•",
}


def _run_context(run_id: int) -> dict[str, Any]:
    """Resolve repo + issue meta once per run_id. Cached by the caller."""
    db = session_scope()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if not run:
            return {}
        repo = db.query(Repository).filter(Repository.id == run.repo_id).first()
        ctx: dict[str, Any] = {
            "run_id": run.id,
            "kind": run.kind,
            "repo_id": run.repo_id,
            "repo_full": f"{repo.upstream_owner}/{repo.upstream_name}" if repo else None,
        }
        if run.issue_id:
            issue = db.query(Issue).filter(Issue.id == run.issue_id).first()
            if issue:
                ctx["issue_id"] = issue.id
                ctx["issue_num"] = issue.github_number
                ctx["issue_title"] = issue.title
        return ctx
    finally:
        db.close()


# -- stage → narration rules (ordered, first match wins) -------------------

_RULES: list[tuple[str, str, str | None]] = [
    # (stage, regex on message, output template). Empty stage matches any.
    # Templates can reference {repo}, {issue}, {kind}, plus named regex groups.
    ("fetch_metadata", r"metadata:\s*lang=(?P<lang>\S+)\s+stars=(?P<stars>\d+)",
     "fetch|📥 {repo} — {lang}, {stars}⭐"),
    ("score_health", r"health\s+score=(?P<score>\d+)\s+verdict=(?P<verdict>\w+)",
     "health|💯 {repo} — health {score} ({verdict})"),
    ("fetch_profile", r"profile:\s*primary=(?P<primary>\S+)",
     "profile|📋 {repo} — primary language {primary}"),
    ("build_code_map", r"^(?:->\s*build_code_map|stage (?:started|completed): build_code_map)",
     None),  # filter — internal step header
    ("analyze_pr_patterns", r"analyzed\s+(?P<n>\d+)\s+merged\s+PRs",
     "patterns|🧭 {repo} — sampled {n} merged PRs"),
    ("scan_no_brainers", r"found\s+(?P<n>\d+)",
     "nobrainer|✨ {repo} — {n} no-brainer opportunities"),
    ("detect_issues", r"detected\s+(?P<n>\d+)",
     "issue|🎯 {repo} — {n} eligible issues detected"),
    ("kickoff_engagement", r"queued\s+(?P<n>\d+)\s+engagement",
     "comment|💬 {repo} — queued {n} engagement run(s)"),
    ("reproduce", r"repro_confidence=(?P<conf>[0-9.]+)",
     "repro|🔬 issue #{issue} — reproduced, confidence {conf}"),
    # Match "below threshold", "below_threshold", "low threshold", "low_threshold"
    # so the silent-skip safety rule shows up clearly on /live.
    ("reproduce", r"(low|below)[\s_]*threshold",
     "warn|⚠️ issue #{issue} — couldn't reproduce; skipping silently"),
    ("first_comment", r"first-contact attempt \d+ invalid",
     None),  # filter — internal retry noise
    ("first_comment", r"posted",
     "post|📨 issue #{issue} — posted first-contact comment"),
    ("mark_commented", "",
     "wait|🕒 issue #{issue} — waiting for the maintainer"),
    ("plan_fix", r"^(?:->\s*plan_fix|stage started: plan_fix)",
     "fix|🛠 issue #{issue} — drafting a fix plan"),
    ("generate_patch", r"^(?:->\s*generate_patch|stage started: generate_patch)",
     "fix|🛠 issue #{issue} — generating patch with Codex"),
    ("validate", r"validate",
     "validate|🧪 issue #{issue} — running tests against the patch"),
    ("guardrail", r"reject",
     "warn|⚠️ issue #{issue} — guardrail rejected the patch"),
    ("push_branch", "",
     "fix|🛠 issue #{issue} — pushed branch to fork"),
    ("post_comment", r"posted",
     "post|📨 issue #{issue} — posted PR-precursor comment"),
    ("open_pr", "",
     "pr|🚀 issue #{issue} — opening pull request"),
    ("schedule_traction", "",
     "traction|📈 issue #{issue} — watching for PR traction"),
]


# Generic pipeline lifecycle (no stage)
_LIFECYCLE_RULES: list[tuple[str, str]] = [
    (r"^start\s+(?P<kind>\w+)\s+pipeline", "info|• {repo} — starting {kind} pipeline"),
    (r"^pipeline\s+complete", "done|✅ {repo} — pipeline complete"),
    (r"^cancelled", "warn|⚠️ {repo} — run cancelled"),
    (r"^failed:", "warn|⚠️ {repo} — run failed"),
]


_ISSUE_PLACEHOLDER = re.compile(r"\{issue\}")
_REPO_PLACEHOLDER = re.compile(r"\{repo\}")


def _format(template: str, *, ctx: dict[str, Any], match: re.Match | None) -> str:
    repo = ctx.get("repo_full") or f"repo {ctx.get('repo_id', '?')}"
    issue_num = ctx.get("issue_num")
    text = _REPO_PLACEHOLDER.sub(repo, template)
    text = text.replace("{issue}", str(issue_num) if issue_num else "?")
    text = text.replace("{kind}", ctx.get("kind", "pipeline"))
    if match:
        for k, v in match.groupdict().items():
            text = text.replace("{" + k + "}", str(v))
    return text


def narrate(
    *,
    run_id: int,
    stage: str | None,
    level: str | None,
    message: str | None,
    meta: dict[str, Any] | None = None,
    ctx: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return {"text", "category", "icon", "level", "run_id"} or None to filter."""
    msg = (message or "").strip()
    if not msg:
        return None
    if ctx is None:
        ctx = _run_context(run_id)

    # Warnings/errors always surface (unless explicitly filtered above)
    rules = [r for r in _RULES if r[0] == (stage or "")]
    for _stage, pattern, template in rules:
        if pattern == "":
            m = None
        else:
            m = re.search(pattern, msg, re.IGNORECASE)
            if not m:
                continue
        if template is None:
            return None  # explicit filter
        cat, _, body = template.partition("|")
        return {
            "run_id": run_id,
            "stage": stage,
            "level": level or "info",
            "category": cat,
            "icon": CATEGORIES.get(cat, "•"),
            "repo": ctx.get("repo_full"),
            "issue_num": ctx.get("issue_num"),
            "text": _format(body.split(" ", 1)[1] if " " in body else body, ctx=ctx, match=m),
        }

    # Lifecycle (no stage) — `start {kind} pipeline`, `pipeline complete`, etc.
    if not stage:
        for pattern, template in _LIFECYCLE_RULES:
            m = re.search(pattern, msg, re.IGNORECASE)
            if not m:
                continue
            cat, _, body = template.partition("|")
            return {
                "run_id": run_id,
                "stage": None,
                "level": level or "info",
                "category": cat,
                "icon": CATEGORIES.get(cat, "•"),
                "text": _format(body.split(" ", 1)[1] if " " in body else body, ctx=ctx, match=m),
            }

    # Surface warnings even if no rule matched
    if (level or "").lower() in ("warn", "warning", "error"):
        return {
            "run_id": run_id,
            "stage": stage,
            "level": level,
            "category": "warn",
            "icon": "⚠️",
            "repo": ctx.get("repo_full"),
            "issue_num": ctx.get("issue_num"),
            "text": msg if len(msg) < 200 else msg[:197] + "…",
        }

    # Default: filter out (internal noise)
    return None
