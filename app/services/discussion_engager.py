"""Discussion engager — auto-replies to other contributors' comments on
issues we've already first-contacted.

This is the second wave of engagement: once we've left a first-contact comment,
sometimes another non-maintainer contributor jumps in with a question or a
related observation. Adding a useful reply (e.g. sharing reproduction steps,
clarifying a detail) builds community presence without spamming.

Strictly rate-limited per `app.config.settings`:
  - `discussion_max_per_day` global cap
  - `discussion_min_days_between_replies_per_issue` per-issue cap
  - `discussion_window_days` — ignore comments older than this
  - Skip threads where a maintainer has spoken since our first-contact
    (the engagement poller handles those — promoting → engaged / declined)
  - Skip if commenting mode disables replies? No: replies are commenting,
    always allowed.

Voice rules in `build_docs/policies/engagement_voice.md` apply. Validation
is similar to first-contact but allows even shorter replies.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import settings
from app.db.models import Issue, IssueComment, Repository, User
from app.db.session import session_scope
from app.services import openai_client
from app.services.engagement_poller import _MAINTAINER_ASSOCIATIONS, _parse_iso
from app.services.github_client import GitHubClient, GitHubError
from app.utils.logging import get_logger

_log = get_logger(__name__)

_FILE_REF_RE = re.compile(r"`[^`]+\.[a-z0-9_]+(?::[A-Za-z0-9_]+)?`")
_BANNED = (
    "Can I work", "may I take", "assign me", "Hi!", "Hello", "Thanks for filing",
    "amazing", "super excited", "love this", "by tomorrow", "by friday",
    "ETA", "TODO", "TBD",
)
_QUESTION_HINTS = ("?", "how do", "how can", "is this", "any update", "anyone", "can someone")


def validate_discussion_reply(text: str) -> tuple[bool, str | None]:
    if not text or not text.strip():
        return False, "empty"
    words = text.split()
    if len(words) > 80:
        return False, "too_long"
    if len(words) < 8:
        return False, "too_short"
    low = text.lower()
    for ph in _BANNED:
        if ph.lower() in low:
            return False, f"banned:{ph.strip()}"
    if text.count("?") > 2:
        return False, "too_many_questions"
    if not _FILE_REF_RE.search(text):
        return False, "no_file_reference"
    return True, None


_SYSTEM_PROMPT = (
    "You are a senior open-source contributor leaving a SHORT reply to another "
    "contributor's comment on a GitHub issue you've already engaged with. Voice: "
    "build_docs/policies/engagement_voice.md. Constraints: 2-4 sentences, plain "
    "markdown, no greeting/sign-off, no claiming the issue, no 'Can I work on this', "
    "no timeline. If they asked for repro steps, share what you actually did. If "
    "they hit a related angle, acknowledge it concisely and tie it back to the "
    "root cause (reference one `file.py:function` in backticks). Never deliver "
    "code in a code block — you're discussing, not delivering. Output the reply "
    "only — no preamble."
)

_STUB_REPLY = (
    "Repro: I hit this with `pytest tests/test_parser.py::test_empty` on `main`. "
    "The trace points at `parser.py:tokenize` not guarding the empty-input case "
    "before indexing. If that matches what you're seeing, a small guard there "
    "(or at the call site in `compiler.py:compile`) should clear it.\n"
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _replies_today(db) -> int:
    cutoff = _utcnow() - timedelta(days=1)
    return (
        db.query(IssueComment)
        .filter(
            IssueComment.kind == "discussion_reply",
            IssueComment.status == "posted",
            IssueComment.posted_at >= cutoff,
        )
        .count()
    )


def _last_reply_at(db, issue_id: int) -> datetime | None:
    row = (
        db.query(IssueComment)
        .filter(
            IssueComment.issue_id == issue_id,
            IssueComment.kind == "discussion_reply",
            IssueComment.status == "posted",
        )
        .order_by(IssueComment.id.desc())
        .first()
    )
    if row is None:
        return None
    return _aware(row.posted_at) or _aware(row.created_at)


def _pick_target_comment(
    comments: list[dict],
    *,
    our_comment_ids: set[int],
    first_contact_at: datetime,
    window_days: int,
) -> dict | None:
    """Return the best contributor comment to reply to, or None."""
    cutoff = _utcnow() - timedelta(days=window_days)
    best: dict | None = None
    best_score = 0
    for c in comments:
        cid = c.get("id")
        if cid in our_comment_ids:
            continue
        created = _parse_iso(c.get("created_at")) or _utcnow()
        if created < cutoff or created <= first_contact_at:
            continue
        assoc = (c.get("author_association") or "").upper()
        if assoc in _MAINTAINER_ASSOCIATIONS:
            return None  # poller territory; do not insert
        body = (c.get("body") or "").strip()
        if len(body) < 20:
            continue
        score = 1
        low = body.lower()
        for hint in _QUESTION_HINTS:
            if hint in low:
                score += 2
                break
        if score > best_score:
            best_score = score
            best = c
    return best


def _draft_reply(issue: Issue, target_comment: dict) -> str | None:
    target_body = (target_comment.get("body") or "").strip()
    if len(target_body) > 800:
        target_body = target_body[:800] + " […truncated]"
    repro = (issue.reproduction_log or "").strip()
    if len(repro) > 600:
        repro = repro[:600] + " […truncated]"
    user_prompt = (
        f"Issue #{issue.github_number}: {issue.title or '(no title)'}\n\n"
        f"Another contributor wrote:\n>>>\n{target_body}\n<<<\n\n"
        f"Our reproduction notes:\n{repro or '(none)'}\n\n"
        "Write the reply per the system rules. Output plain markdown only."
    )
    for _ in range(2):
        candidate = openai_client.chat(
            system=_SYSTEM_PROMPT, user=user_prompt,
            max_tokens=300, temperature=0.4, stub=_STUB_REPLY,
        )
        candidate = (candidate or "").strip()
        ok, _reason = validate_discussion_reply(candidate)
        if ok:
            return candidate
    return None


def reply_for_issue(
    db,
    issue: Issue,
    gh: GitHubClient,
) -> str:
    """Process one issue. Returns outcome label."""
    repo = db.query(Repository).filter(Repository.id == issue.repo_id).first()
    if not repo:
        return "no_repo"
    if repo.paused:
        return "repo_paused"
    full = f"{repo.upstream_owner}/{repo.upstream_name}"

    first_contact = (
        db.query(IssueComment)
        .filter(
            IssueComment.issue_id == issue.id,
            IssueComment.kind == "first_contact",
            IssueComment.status == "posted",
        )
        .order_by(IssueComment.id.asc())
        .first()
    )
    if first_contact is None:
        return "no_first_contact"
    first_contact_at = _aware(first_contact.posted_at) or _utcnow()

    # Per-issue cooldown
    last = _last_reply_at(db, issue.id)
    if last and (_utcnow() - last) < timedelta(days=settings.discussion_min_days_between_replies_per_issue):
        return "cooldown"

    our_ids = {
        cid
        for (cid,) in db.query(IssueComment.github_comment_id).filter(
            IssueComment.issue_id == issue.id,
            IssueComment.github_comment_id.isnot(None),
        )
    }

    try:
        comments = gh.list_issue_comments(full, issue.github_number)
    except GitHubError:
        return "github_error"

    target = _pick_target_comment(
        comments, our_comment_ids=our_ids,
        first_contact_at=first_contact_at,
        window_days=settings.discussion_window_days,
    )
    if target is None:
        return "no_target"

    text = _draft_reply(issue, target)
    rec = IssueComment(
        issue_id=issue.id, kind="discussion_reply", drafted_text=text,
        confidence=issue.reproducibility_confidence,
    )
    db.add(rec)
    if not text:
        rec.status = "skipped"
        db.commit()
        return "draft_invalid"
    try:
        resp = gh.create_issue_comment(full, issue.github_number, text)
        rec.posted_text = text
        rec.status = "posted"
        rec.posted_url = resp.get("html_url")
        rec.github_comment_id = resp.get("id")
        rec.posted_at = datetime.now(UTC)
    except GitHubError as exc:
        rec.status = "skipped"
        _log.warning("discussion reply post failed for issue %s: %s", issue.id, exc.message)
        db.commit()
        return "post_failed"
    db.commit()
    _log.info("discussion reply posted on issue %s", issue.id)
    return "posted"


async def run_discussion_engager(ctx: dict[str, Any]) -> dict[str, int]:
    return run_discussion_engager_sync()


def run_discussion_engager_sync() -> dict[str, int]:
    if not settings.discussion_engager_enabled:
        return {"checked": 0, "posted": 0, "skipped": 0, "cap": 0}
    db = session_scope()
    try:
        budget = settings.discussion_max_per_day - _replies_today(db)
        if budget <= 0:
            return {"checked": 0, "posted": 0, "skipped": 0, "cap": settings.discussion_max_per_day}
        user = db.query(User).first()
        gh = GitHubClient.for_user(user)
        issues = (
            db.query(Issue)
            .filter(Issue.status.in_(("commented", "engaged")))
            .order_by(Issue.score.desc().nullslast())
            .all()
        )
        counts = {"checked": 0, "posted": 0, "skipped": 0, "cap": settings.discussion_max_per_day}
        for issue in issues:
            if counts["posted"] >= budget:
                break
            counts["checked"] += 1
            try:
                outcome = reply_for_issue(db, issue, gh)
            except Exception as exc:  # pragma: no cover -- defensive
                _log.warning("discussion engager failed for issue %s: %s", issue.id, exc)
                continue
            if outcome == "posted":
                counts["posted"] += 1
            else:
                counts["skipped"] += 1
        _log.info("discussion engager: %s", counts)
        return counts
    finally:
        db.close()
