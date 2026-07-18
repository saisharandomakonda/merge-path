from __future__ import annotations

import pytest

from app.services.reply_signals import classify_reply, mentions_login


@pytest.mark.parametrize(
    ("body", "expected", "action"),
    [
        ("Do you want to open a PR on it?", "explicit_go_ahead", "open_pr"),
        ("Good catch, thanks. Will take a look.", "positive_feedback", "none"),
        ("Yes, the idea is good so far.", "positive_feedback", "none"),
        ("Can you provide a minimal reproduction?", "needs_information", "review_reply"),
        ("Please post exactly how to reproduce it.", "needs_information", "review_reply"),
        ("I don't think we should skip these commits.", "direction_change", "review_reply"),
        ("This was already fixed in main.", "already_fixed", "stop"),
        ("There's a linked PR for this issue already.", "already_in_progress", "stop"),
        ("This is not supported.", "rejected", "stop"),
        ("The cache is invalidated from this other path.", "neutral", "none"),
    ],
)
def test_classifies_maintainer_intent(body: str, expected: str, action: str) -> None:
    result = classify_reply(body, "MEMBER", "maintainer")
    assert result.signal == expected
    assert result.action_required == action


def test_reputation_warning_wins_over_pr_language() -> None:
    result = classify_reply(
        "Stop spamming random issues. Please feel free to open a PR instead of commenting.",
        "OWNER",
        "maintainer",
    )
    assert result.signal == "reputation_warning"
    assert result.action_required == "pause_repo"
    assert result.is_negative_signal


def test_policy_objection_pauses_repository() -> None:
    result = classify_reply(
        "Please confirm you understand our policy against LLM contributions.",
        "MEMBER",
        "maintainer",
    )
    assert result.signal == "policy_objection"
    assert result.action_required == "pause_repo"


def test_contributor_reply_is_separate_and_mention_is_detected() -> None:
    body = "@saisharan0103 I can reproduce this too."
    mentioned = mentions_login(body, {"saisharan0103"})
    result = classify_reply(body, "CONTRIBUTOR", "contributor", mentions_us=mentioned)
    assert mentioned is True
    assert result.signal == "contributor_context"
    assert result.action_required == "review_reply"
