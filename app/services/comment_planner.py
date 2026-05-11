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

# Extra phrases banned in first-contact comments: claiming the issue, hype, hedges.
_FIRST_CONTACT_BANNED = (
    "Can I work", "may I take", "assign", "assigning", "Hi!", "Hello",
    "Thanks for filing", "amazing", "super excited", "love this", "by tomorrow",
    "by friday", "ETA",
)

_FILE_REF_RE = re.compile(r"`[^`]+\.[a-z0-9_]+(?::[A-Za-z0-9_]+)?`")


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
    if not _FILE_REF_RE.search(text):
        return False, "no_file_function_ref"
    return True, None


def validate_first_contact(text: str) -> tuple[bool, str | None]:
    """Looser than `validate_comment`: a first-contact comment may ask one
    clarifying question and lay out a couple of approaches, so it can run a bit
    longer. It must still be grounded (reference a file) and never claim the
    issue or use hype/hedge language. See build_docs/policies/engagement_voice.md.
    """
    if not text or not text.strip():
        return False, "empty"
    words = text.split()
    if len(words) > 130:
        return False, "too_long"
    if len(words) < 12:
        return False, "too_short"
    low = text.lower()
    for ph in _FIRST_CONTACT_BANNED:
        if ph.lower() in low:
            return False, f"banned:{ph.strip()}"
    if text.count("?") > 2:
        return False, "too_many_questions"
    if not _FILE_REF_RE.search(text):
        return False, "no_file_function_ref"
    return True, None


def _build_user_prompt(issue: Issue, fp: FixPlan | None, branch: str | None) -> str:
    target_first = (fp.target_files or ["app/file.py"])[0] if fp else "app/file.py"
    target_func = (fp.target_functions or ["function"])[0] if fp and fp.target_functions else "function"
    return (
        f"Issue #{issue.github_number}: {issue.title}\n\n"
        f"Reproduction confirmed.\n"
        f"Target: `{target_first}:{target_func}`\n"
        f"Branch: {branch or 'mergepath/...'}\n\n"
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


# --- first-contact comment (engagement pipeline, posted before any code) ---

_FIRST_CONTACT_SYSTEM_PROMPT = (
    "You are a senior open-source contributor leaving a FIRST-CONTACT comment on "
    "an open GitHub issue, before writing any code. Voice spec: "
    "build_docs/policies/engagement_voice.md. The comment must (1) state whether "
    "you reproduced the issue and how, (2) give a one-sentence root-cause "
    "hypothesis pointing at a specific `file.py:function` in backticks, (3) "
    "sketch one or two concrete fix approaches in a short list, (4) offer to open "
    "a focused PR deferentially ('happy to ... if that's the direction — or if "
    "there's a reason it's been left like this, good to know'), (5) optionally ask "
    "ONE clarifying question if genuinely needed. Hard rules: no greeting, no "
    "thanks, no sign-off; never say 'Can I work on this' / 'assign'; no timeline "
    "or ETA; no emoji; no hype words; no code blocks (you are proposing, not "
    "delivering); 3-7 short lines of body text; at most two question marks total. "
    "Output the comment markdown only — no preamble."
)

_FIRST_CONTACT_STUB = (
    "Reproduced this on `main` with `pytest tests/test_parser.py::test_empty`. The "
    "exception comes from `parser.py:tokenize` not guarding the empty-input case "
    "before indexing `tokens[0]`.\n\n"
    "Two ways to fix: (1) early-return an empty token list in `tokenize`, or (2) "
    "guard at the single call site in `compiler.py:compile`. (1) keeps the "
    "contract in one place.\n\n"
    "Happy to open a small PR with (1) plus a regression test if that's the "
    "direction you'd want — or if `tokenize` is intentionally strict here, good "
    "to know before I do.\n"
)


def _build_first_contact_prompt(issue: Issue) -> str:
    body = (issue.body or "").strip()
    if len(body) > 1600:
        body = body[:1600] + " […truncated]"
    repro = (issue.reproduction_log or "").strip()
    if len(repro) > 800:
        repro = repro[:800] + " […truncated]"
    parts = [
        f"Issue #{issue.github_number}: {issue.title or '(no title)'}",
        "",
        "Issue body:",
        body or "(empty)",
    ]
    if repro:
        parts += ["", "Reproduction log (what we observed locally):", repro]
    if issue.reproducibility_confidence is not None:
        parts += ["", f"Reproduction confidence: {float(issue.reproducibility_confidence):.2f}"]
    parts += ["", "Write the first-contact comment per the system rules. Plain markdown. End your response."]
    return "\n".join(parts)


def run_first_contact(repo_id: int, issue_id: int, run_id: int) -> bool:
    """Post the senior-contributor first-contact comment. Returns True if a
    comment was actually posted, False if skipped (low confidence, already
    posted, validation failed, or GitHub error)."""
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        if not issue:
            return False
        existing = (
            db.query(IssueComment)
            .filter(IssueComment.issue_id == issue.id, IssueComment.status == "posted")
            .first()
        )
        if existing:
            emit_log(run_id, "info", "comment already posted; skipping", stage="first_comment")
            return False
        if (issue.reproducibility_confidence or 0) < 0.7:
            emit_log(run_id, "info", "skipping first-contact comment: low confidence", stage="first_comment")
            return False

        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo:
            return False

        user_prompt = _build_first_contact_prompt(issue)
        text: str | None = None
        for attempt in range(2):
            candidate = openai_client.chat(
                system=_FIRST_CONTACT_SYSTEM_PROMPT,
                user=user_prompt,
                max_tokens=400,
                temperature=0.4,
                stub=_FIRST_CONTACT_STUB,
            )
            candidate = (candidate or "").strip()
            ok, reason = validate_first_contact(candidate)
            if ok:
                text = candidate
                break
            emit_log(run_id, "warn", f"first-contact attempt {attempt+1} invalid: {reason}", stage="first_comment")

        c = IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            drafted_text=text,
            confidence=issue.reproducibility_confidence,
        )
        db.add(c)
        posted = False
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
                posted = True
            except GitHubError as exc:
                emit_log(run_id, "warn", f"first-contact post failed: {exc.code}", stage="first_comment")
                c.status = "skipped"
        else:
            c.status = "skipped"
        db.commit()
        return posted
    finally:
        db.close()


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
