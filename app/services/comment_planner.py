"""Issue comment generator + poster.

We draft maintainer-style comments via the OpenAI Chat API (the Codex CLI is
overkill for plain text generation). All validation rules from
`prompts/03_issue_comment.md` still apply (≤100 words, no banned phrases,
must reference file:function). On any LLM failure we drop the comment and
proceed to PR open — a clean PR with a good description beats a forced
comment.
"""

from __future__ import annotations

import re

from app.db.models import (
    FixPlan,
    Issue,
    IssueComment,
    PullRequest,
    Repository,
    User,
)
from app.db.session import session_scope
from app.log_bus import emit_log
from app.services import openai_client
from app.services.github_client import GitHubClient, GitHubError

_BANNED_PHRASES = ("Can I", "may I", "Hi ", "Thanks ", "TODO", "TBD")


def validate_comment(text: str) -> tuple[bool, str | None]:
    if not text or not text.strip():
        return False, "empty"
    words = text.split()
    if len(words) > 100:
        return False, "too_long"
    for ph in _BANNED_PHRASES:
        if ph.lower() in text.lower():
            return False, f"banned:{ph.strip()}"
    if text.count("?") > 2:
        return False, "too_many_questions"
    if not re.search(r"`[^`]+\.[a-z]+(?::[a-z_]+)?`", text):
        return False, "no_file_function_ref"
    return True, None


def _build_user_prompt(issue: Issue, fp: FixPlan | None, branch: str | None) -> str:
    target_first = (fp.target_files or ["app/file.py"])[0] if fp else "app/file.py"
    target_func = (fp.target_functions or ["function"])[0] if fp and fp.target_functions else "function"
    return (
        f"Issue #{issue.github_number}: {issue.title}\n\n"
        f"Reproduction confirmed.\n"
        f"Target: `{target_first}:{target_func}`\n"
        f"Branch: {branch or 'patchpilot/...'}\n\n"
        "Write a 3-5 line comment per the system rules. Plain markdown. End your response."
    )


_SYSTEM_PROMPT = (
    "You are a senior open-source contributor leaving a brief, factual comment "
    "on a GitHub issue. The comment must sound like a real human contributor. "
    "Rules: max 5 lines of body text excluding code blocks/lists; no greetings; "
    "no thanks; no apology; do NOT say 'Can I work on this?'; do not promise "
    "timelines; reference exact file:function paths in backticks; past tense for "
    "what you did, future tense for the PR. Output the comment markdown only — "
    "no preamble, no closing remarks."
)

_STUB_COMMENT = (
    "I reproduced this on latest main (abcdef0).\n\n"
    "**Repro:** ran the snippet from the issue body.\n"
    "**Expected:** clean exit.\n"
    "**Actual:** exception raised.\n\n"
    "Root cause looks like `parser.py:parse` — empty input not guarded.\n\n"
    "Opening a focused PR with a regression test shortly.\n"
)


def run(repo_id: int, issue_id: int, run_id: int) -> None:
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        if not issue:
            return
        # idempotency: skip if already posted
        existing = (
            db.query(IssueComment)
            .filter(IssueComment.issue_id == issue.id, IssueComment.status == "posted")
            .first()
        )
        if existing:
            emit_log(run_id, "info", "comment already posted; skipping", stage="post_comment")
            return

        if (issue.reproducibility_confidence or 0) < 0.7:
            emit_log(run_id, "info", "skipping comment: low confidence", stage="post_comment")
            return

        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo:
            return
        fp = db.query(FixPlan).filter(FixPlan.issue_id == issue.id).order_by(FixPlan.id.desc()).first()
        pr = (
            db.query(PullRequest)
            .filter(PullRequest.repo_id == repo.id, PullRequest.issue_id == issue.id)
            .first()
        )
        user_prompt = _build_user_prompt(issue, fp, pr.fork_branch_name if pr else None)

        text: str | None = None
        for attempt in range(2):
            candidate = openai_client.chat(
                system=_SYSTEM_PROMPT,
                user=user_prompt,
                max_tokens=300,
                temperature=0.3,
                stub=_STUB_COMMENT,
            )
            candidate = (candidate or "").strip()
            ok, reason = validate_comment(candidate)
            if ok:
                text = candidate
                break
            emit_log(run_id, "warn", f"comment attempt {attempt+1} invalid: {reason}", stage="post_comment")

        c = IssueComment(
            issue_id=issue.id,
            drafted_text=text,
            confidence=issue.reproducibility_confidence,
        )
        db.add(c)
        if text:
            user = db.query(User).filter(User.id == repo.user_id).first()
            try:
                gh = GitHubClient.for_user(user)
                resp = gh.create_issue_comment(
                    f"{repo.upstream_owner}/{repo.upstream_name}", issue.github_number, text
                )
                c.posted_text = text
                c.status = "posted"
                c.posted_url = resp.get("html_url")
                c.github_comment_id = resp.get("id")
            except GitHubError as exc:
                emit_log(run_id, "warn", f"comment post failed: {exc.code}", stage="post_comment")
                c.status = "skipped"
        else:
            c.status = "skipped"
        db.commit()
    finally:
        db.close()
