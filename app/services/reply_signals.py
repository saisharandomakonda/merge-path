"""Deterministic, auditable classification for replies to Mergepath comments.

The classifier is deliberately conservative.  A maintainer reply is not a
go-ahead by default: only an explicit invitation to contribute (or assignment,
handled by the engagement poller) may start implementation work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CLASSIFIER_VERSION = "rules-v1"
GOOD_SIGNALS = frozenset({"explicit_go_ahead", "positive_feedback"})
NEGATIVE_SIGNALS = frozenset(
    {
        "reputation_warning",
        "policy_objection",
        "rejected",
        "duplicate",
        "already_fixed",
        "already_in_progress",
    }
)
STOP_SIGNALS = NEGATIVE_SIGNALS
REVIEW_SIGNALS = frozenset({"needs_information", "question", "direction_change"})

_MAINTAINER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

_REPUTATION_WARNING_HINTS = (
    "stop spamming",
    "spamming our",
    "spamming the",
    "low-value comment",
    "low value comment",
    "adds nothing",
    "added no value",
    "no value to the discussion",
    "just commenting on issues",
    "random issues",
    "will be blocked",
    "you will be blocked",
    "actually implement",
)
_POLICY_OBJECTION_HINTS = (
    "policy against llm",
    "policy against ai",
    "llm contributions are not",
    "ai contributions are not",
    "automated contributions are not",
)
_DUPLICATE_HINTS = ("duplicate of", "already a duplicate", "duplicate issue")
_ALREADY_FIXED_HINTS = (
    "already fixed",
    "fixed in",
    "fixed at head",
    "has been fixed",
    "has been solved",
    "solved in main",
    "resolved in main",
    "this is resolved",
    "now resolved",
    "merged the fix",
)
_ALREADY_IN_PROGRESS_HINTS = (
    "already have a pr",
    "already has a pr",
    "linked pr",
    "pull request already",
    "pr already",
    "someone is working on",
    "picked up by an internal",
)
_REJECTION_HINTS = (
    "won't fix",
    "wontfix",
    "wont fix",
    "not planned",
    "out of scope",
    "not accepting",
    "won't be accepted",
    "wont be accepted",
    "by design",
    "not really an issue",
    "do not support",
    "does not support",
    "not supported",
)
_NEEDS_INFORMATION_HINTS = (
    "can you provide",
    "could you provide",
    "please provide",
    "need more info",
    "needs more info",
    "need a repro",
    "minimal repro",
    "please reproduce",
    "how to reproduce",
    "post exactly how to reproduce",
    "steps to reproduce",
    "paste the traceback",
    "share the traceback",
)
_DIRECTION_CHANGE_HINTS = (
    "not the right track",
    "i don't think we should",
    "i do not think we should",
    "actual solution",
    "instead of",
    "best approach is",
    "the issue here is",
    "this looks like",
)
_EXPLICIT_GO_AHEAD_HINTS = (
    "fix would be welcome",
    "a fix would be welcome",
    "pr welcome",
    "pull request welcome",
    "happy to review",
    "go ahead",
    "please send a pr",
    "please open a pr",
    "open a pr on",
    "open a pr?",
    "open a pr ?",
    "open a draft pr",
    "raise the pr",
    "submit a pr",
    "want to open a pr",
    "do you want to open a pr",
    "you can work on",
)
_POSITIVE_FEEDBACK_HINTS = (
    "good catch",
    "sounds good",
    "looks good",
    "great suggestion",
    "reasonable suggestion",
    "that makes sense",
    "i agree",
    "we agree",
    "helpful",
    "idea is good",
    "good so far",
)


@dataclass(frozen=True)
class ReplySignal:
    signal: str
    reason: str
    action_required: str
    is_good_signal: bool = False
    is_negative_signal: bool = False


def mentions_login(body: str | None, logins: set[str]) -> bool:
    """Return whether a GitHub comment explicitly @mentions one of our logins."""
    text = body or ""
    for login in logins:
        normalized = login.strip().lstrip("@")
        if normalized and re.search(rf"(?<![\w-])@{re.escape(normalized)}(?![\w-])", text, re.IGNORECASE):
            return True
    return False


def _has(text: str, hints: tuple[str, ...]) -> str | None:
    return next((hint for hint in hints if hint in text), None)


def classify_reply(
    body: str | None,
    association: str | None,
    responder_kind: str,
    *,
    mentions_us: bool = False,
) -> ReplySignal:
    """Classify one reply with a stable reason and operator action.

    Ordering is safety-critical: reputation and policy objections win over a
    phrase such as "open a PR" that may appear later in the same warning.
    """
    if responder_kind == "bot":
        return ReplySignal("bot", "automated_responder", "none")
    if responder_kind != "maintainer" or (association or "").upper() not in _MAINTAINER_ASSOCIATIONS:
        return ReplySignal(
            "contributor_context",
            "external_contributor_reply",
            "review_reply" if mentions_us else "none",
        )

    text = re.sub(r"\s+", " ", body or "").strip().lower()
    if not text:
        return ReplySignal("neutral", "empty_or_non_text_reply", "none")

    ordered_rules: tuple[tuple[str, tuple[str, ...], str], ...] = (
        ("reputation_warning", _REPUTATION_WARNING_HINTS, "pause_repo"),
        ("policy_objection", _POLICY_OBJECTION_HINTS, "pause_repo"),
        ("duplicate", _DUPLICATE_HINTS, "stop"),
        ("already_fixed", _ALREADY_FIXED_HINTS, "stop"),
        ("already_in_progress", _ALREADY_IN_PROGRESS_HINTS, "stop"),
        ("rejected", _REJECTION_HINTS, "stop"),
        ("needs_information", _NEEDS_INFORMATION_HINTS, "review_reply"),
        ("direction_change", _DIRECTION_CHANGE_HINTS, "review_reply"),
        ("explicit_go_ahead", _EXPLICIT_GO_AHEAD_HINTS, "open_pr"),
        ("positive_feedback", _POSITIVE_FEEDBACK_HINTS, "none"),
    )
    for signal, hints, action in ordered_rules:
        matched = _has(text, hints)
        if matched:
            return ReplySignal(
                signal,
                f"matched:{matched}",
                action,
                is_good_signal=signal in GOOD_SIGNALS,
                is_negative_signal=signal in NEGATIVE_SIGNALS,
            )

    if "?" in text:
        return ReplySignal("question", "maintainer_question", "review_reply")
    return ReplySignal("neutral", "maintainer_reply_without_explicit_intent", "none")
