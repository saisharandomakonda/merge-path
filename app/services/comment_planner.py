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
from datetime import UTC, datetime

from app.db.models import (
    FixPlan,
    Issue,
    IssueComment,
    IssueInvestigation,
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
    "by friday", "ETA", "likely fix direction", "likely next step",
    "possible next step", "potential implications", "significant complexity",
    "would it be feasible", "it may be useful to consider", "the issue indicates",
    "the issue seems", "what specific", "are there any specific",
)

_FILE_REF_RE = re.compile(r"`[^`]+\.[a-z0-9_]+(?::[A-Za-z0-9_]+)?`")
_TECH_REF_RE = re.compile(r"`[^`]{2,120}`")
_GROUNDING_RE = re.compile(
    r"\b(reproduced|tried|checked|looked|looks like|seems|fails|error|traceback|suspect|points to|narrow)\b",
    re.IGNORECASE,
)
_CLEAR_REPRO_SIGNAL_RE = re.compile(
    r"\b(steps to reproduce|expected|actual|stack trace|traceback|minimal repro|reproduction steps|"
    r"reproduced locally|observed locally|ran .+ ->|command_attempt)\b",
    re.IGNORECASE,
)


def _contains_banned_phrase(text: str, phrase: str) -> bool:
    """Match banned language as words, not accidental substrings.

    The previous substring check treated ordinary words such as ``details`` as
    the banned standalone term ``ETA`` and discarded otherwise valid drafts.
    """
    escaped = re.escape(phrase.strip()).replace(r"\ ", r"\s+")
    return re.search(rf"(?<!\w){escaped}(?!\w)", text, re.IGNORECASE) is not None

_FIRST_CONTACT_STYLE_GUIDES = {
    "code_path": (
        "Style: code-path note. Start with what the issue appears to hit, name "
        "the most relevant file/function only if present in the evidence, then "
        "give one small fix direction. Do not claim local reproduction."
    ),
    "repro_detail": (
        "Style: repro-detail note. Use this only if the evidence says we "
        "actually observed a failure or the issue has very explicit repro "
        "details. If there is no local run, say 'the repro details point to' "
        "instead of 'I reproduced'."
    ),
    "thread_context": (
        "Style: thread-context note. Refer to one useful detail from the issue "
        "or prior comments, then state the likely interpretation and one next "
        "step. Keep it conversational and short."
    ),
    "one_gap_question": (
        "Style: one-gap question. State the current read of the issue, then ask "
        "exactly one missing question that would change the fix path. Do not add "
        "a second question."
    ),
    "fix_direction": (
        "Style: fix-direction note. Give one concrete implementation direction "
        "and the regression test shape. Mention a PR only conditionally, without "
        "claiming the issue."
    ),
}


def validate_comment(text: str) -> tuple[bool, str | None]:
    if not text or not text.strip():
        return False, "empty"
    words = text.split()
    if len(words) > 100:
        return False, "too_long"
    for ph in _BANNED_PHRASES:
        if _contains_banned_phrase(text, ph):
            return False, f"banned:{ph.strip()}"
    if text.count("?") > 2:
        return False, "too_many_questions"
    if not _FILE_REF_RE.search(text):
        return False, "no_file_function_ref"
    if not _TECH_REF_RE.search(text) and not _GROUNDING_RE.search(text):
        return False, "no_grounding"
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
    for ph in _FIRST_CONTACT_BANNED:
        if _contains_banned_phrase(text, ph):
            return False, f"banned:{ph.strip()}"
    if text.count("?") > 2:
        return False, "too_many_questions"
    if not _FILE_REF_RE.search(text) and not _TECH_REF_RE.search(text) and not _GROUNDING_RE.search(text):
        return False, "no_grounding"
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
    "hypothesis pointing at a specific file/function only if the evidence supports it, (3) "
    "sketch one or two concrete fix approaches in a short list, (4) offer to open "
    "a focused PR deferentially ('happy to ... if that's the direction — or if "
    "there's a reason it's been left like this, good to know'), (5) optionally ask "
    "ONE clarifying question if genuinely needed. Hard rules: no greeting, no "
    "thanks, no sign-off; never say 'Can I work on this' / 'assign'; no timeline "
    "or ETA; no emoji; no hype words; no code blocks (you are proposing, not "
    "delivering); 3-7 short lines of body text; at most two question marks total. "
    "Use only facts from the issue body and issue investigation summary; do not "
    "invent file names, commands, reproduction status, or test results. "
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


_FIRST_CONTACT_SYSTEM_PROMPT = (
    "You are a senior open-source contributor leaving a FIRST-CONTACT comment on "
    "an open GitHub issue, before writing any code. Voice spec: "
    "build_docs/policies/engagement_voice.md. Follow the requested comment style. "
    "The comment must include one concrete observation from the issue or "
    "investigation, one likely next step or fix direction, and at most one useful "
    "question. Ask no question if the only available question is broad product "
    "impact or prioritization. Prefer 45-90 words. Use direct contributor wording "
    "like '`X` is the part I would inspect first' or 'For a PR, I would start by ...'. "
    "Avoid generic phrases like 'the issue indicates', 'likely next step', "
    "'potential implications', 'significant complexity', 'what specific', or "
    "'would it be feasible'. It may mention a focused PR only conditionally. Hard rules: no "
    "greeting, no thanks, no sign-off; never say 'Can I work on this' / 'assign'; "
    "no timeline or ETA; no emoji; no hype words; no code blocks; 2-5 short "
    "sentences or 3-6 short lines; at most two question marks total. Do not say "
    "'I reproduced', 'confirmed', or name a command unless the investigation "
    "explicitly says we observed that result locally. Use only facts from the "
    "issue body and issue investigation summary; do not invent file names, "
    "commands, reproduction status, or test results. Output the comment markdown "
    "only - no preamble."
)

_FIRST_CONTACT_STUB = (
    "The report points at the empty-input path in `parser.py:tokenize`, where "
    "`tokens[0]` is read before the list is known to be non-empty.\n\n"
    "A focused fix would keep the guard inside `tokenize` so callers share one "
    "contract, plus a regression test for an empty input string.\n\n"
    "Happy to open that PR if this is the direction maintainers want; if empty "
    "input is meant to stay strict, the missing piece is the expected error shape.\n"
)


_COMMENT_FORBIDDEN_PAUSE_REASON = "github_comment_forbidden"


def _pause_repo_on_comment_forbidden(repo: Repository, exc: GitHubError) -> bool:
    if exc.code != "forbidden":
        return False
    repo.paused = True
    repo.pause_reason = _COMMENT_FORBIDDEN_PAUSE_REASON
    return True


def _actual_repro_evidence(issue: Issue, investigation: IssueInvestigation | None) -> bool:
    text = f"{issue.reproduction_log or ''}\n"
    if investigation and isinstance(investigation.structured, dict):
        evidence = investigation.structured.get("evidence") or {}
        for attempt in evidence.get("command_attempts") or []:
            command = str(attempt.get("command") or "")
            stdout = str(attempt.get("stdout") or "")
            stderr = str(attempt.get("stderr") or "")
            if command and command != "git rev-parse --short HEAD" and (stdout or stderr):
                text += f"\ncommand_attempt {command} {stdout} {stderr}"
    return bool(_CLEAR_REPRO_SIGNAL_RE.search(text))


def _select_first_contact_style(issue: Issue, investigation: IssueInvestigation | None = None) -> str:
    """Pick a small style variant so comments stay natural across batches."""
    payload = investigation.structured if investigation and isinstance(investigation.structured, dict) else {}
    evidence = payload.get("evidence") or {}
    comments = payload.get("comments") or {}
    candidate_files = evidence.get("candidate_files") or []
    file_refs = evidence.get("file_refs") or []

    styles: list[str] = []
    if _actual_repro_evidence(issue, investigation):
        styles.append("repro_detail")
    if candidate_files or file_refs or (issue.repro_checks or {}).get("file_hint"):
        styles.append("code_path")
        styles.append("fix_direction")
    if comments.get("total_comments", 0):
        styles.append("thread_context")
    if not candidate_files or float(evidence.get("strength_score") or 0) < 0.45:
        styles.append("one_gap_question")
    if not styles:
        styles = ["code_path", "one_gap_question", "fix_direction"]

    return styles[int(issue.github_number or issue.id or 0) % len(styles)]


def _build_first_contact_prompt(issue: Issue, investigation: IssueInvestigation | None = None) -> str:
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
    if investigation and investigation.markdown_summary:
        summary = investigation.markdown_summary[:2500]
        parts += [
            "",
            "Issue investigation summary. Use this as evidence context; do not contradict it:",
            summary,
        ]
    style_name = _select_first_contact_style(issue, investigation)
    parts += [
        "",
        f"Comment style to use: {style_name}",
        _FIRST_CONTACT_STYLE_GUIDES[style_name],
        "",
        "Write the first-contact comment per the system rules. Plain markdown. End your response.",
    ]
    return "\n".join(parts)


def _build_first_contact_retry_prompt(base_prompt: str, reason: str | None) -> str:
    guidance = {
        "no_grounding": (
            "Include one concrete technical observation grounded in the supplied issue or "
            "investigation. Use a cited code symbol/path only when the evidence contains it."
        ),
        "too_many_questions": "Ask at most one useful clarifying question.",
        "too_long": "Keep the rewrite between 45 and 90 words.",
        "too_short": "Add one concrete observation and one focused fix or investigation direction.",
    }.get(reason or "", "Remove the rejected wording while preserving only grounded facts.")
    return (
        f"{base_prompt}\n\n"
        f"A previous draft failed validation with `{reason or 'unknown'}`. {guidance} "
        "Rewrite the comment from scratch and output only the corrected markdown."
    )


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

        investigation = (
            db.query(IssueInvestigation)
            .filter(IssueInvestigation.issue_id == issue.id)
            .order_by(IssueInvestigation.created_at.desc())
            .first()
        )
        if not investigation or investigation.decision != "comment":
            emit_log(run_id, "warn", "skipping first-contact comment: no comment decision", stage="first_comment")
            return False

        user_prompt = _build_first_contact_prompt(issue, investigation)
        attempt_prompt = user_prompt
        text: str | None = None
        for attempt in range(2):
            candidate = openai_client.chat(
                system=_FIRST_CONTACT_SYSTEM_PROMPT,
                user=attempt_prompt,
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
            attempt_prompt = _build_first_contact_retry_prompt(user_prompt, reason)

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
                c.posted_at = datetime.now(UTC)
                posted = True
            except GitHubError as exc:
                emit_log(run_id, "warn", f"first-contact post failed: {exc.code}", stage="first_comment")
                if _pause_repo_on_comment_forbidden(repo, exc):
                    emit_log(
                        run_id,
                        "warn",
                        "repo paused: github_comment_forbidden",
                        stage="first_comment",
                    )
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
                c.posted_at = datetime.now(UTC)
            except GitHubError as exc:
                emit_log(run_id, "warn", f"comment post failed: {exc.code}", stage="post_comment")
                if _pause_repo_on_comment_forbidden(repo, exc):
                    emit_log(run_id, "warn", "repo paused: github_comment_forbidden", stage="post_comment")
                c.status = "skipped"
        else:
            c.status = "skipped"
        db.commit()
    finally:
        db.close()
