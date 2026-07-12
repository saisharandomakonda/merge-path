"""Narrator: raw log events → friendly commentary, or filtered out."""

from __future__ import annotations

from app.services.narrator import narrate

_CTX = {
    "run_id": 42,
    "kind": "onboarding",
    "repo_id": 7,
    "repo_full": "demoorg/demo",
    "issue_num": None,
}
_CTX_ISSUE = {**_CTX, "kind": "engagement", "issue_num": 101, "issue_id": 555}


def test_narrates_health_score():
    out = narrate(
        run_id=42, stage="score_health", level="info",
        message="health score=88 verdict=alive", ctx=_CTX,
    )
    assert out is not None
    assert "demoorg/demo" in out["text"]
    assert "88" in out["text"]
    assert out["category"] == "health"


def test_narrates_first_comment_posted():
    out = narrate(
        run_id=42, stage="first_comment", level="info",
        message="first-contact posted", ctx=_CTX_ISSUE,
    )
    assert out is not None
    assert "#101" in out["text"]
    assert out["category"] == "post"


def test_filters_internal_noise():
    # build_code_map header is filtered out
    out = narrate(
        run_id=42, stage="build_code_map", level="info",
        message="-> build_code_map", ctx=_CTX,
    )
    assert out is None

    completed = narrate(
        run_id=42, stage="build_code_map", level="info",
        message="stage completed: build_code_map", ctx=_CTX,
    )
    assert completed is None


def test_filters_retry_invalid_drafts():
    out = narrate(
        run_id=42, stage="first_comment", level="warn",
        message="first-contact attempt 1 invalid: empty", ctx=_CTX_ISSUE,
    )
    assert out is None


def test_surfaces_unknown_warnings():
    out = narrate(
        run_id=42, stage="some_stage", level="warn",
        message="something weird happened", ctx=_CTX,
    )
    assert out is not None
    assert out["category"] == "warn"


def test_lifecycle_start_pipeline():
    out = narrate(
        run_id=42, stage=None, level="info",
        message="start onboarding pipeline", ctx=_CTX,
    )
    assert out is not None
    assert "onboarding" in out["text"]


def test_returns_repo_and_issue_fields():
    out = narrate(
        run_id=42, stage="score_health", level="info",
        message="health score=88 verdict=alive", ctx=_CTX,
    )
    assert out["repo"] == "demoorg/demo"
    assert out["issue_num"] is None


def test_repro_narration_with_confidence():
    out = narrate(
        run_id=42, stage="reproduce", level="info",
        message="repro_confidence=0.87 (above threshold)", ctx=_CTX_ISSUE,
    )
    assert out is not None
    assert out["category"] == "repro"
    assert "0.87" in out["text"]


def test_repro_below_threshold_with_underscore_is_narrated():
    # The orchestrator raises _Abandon("repro_confidence_below_threshold")
    # which becomes a log message with underscores. Narrator should still
    # render the "couldn't reproduce; skipping silently" line.
    out = narrate(
        run_id=42, stage="reproduce", level="warn",
        message="repro_confidence_below_threshold", ctx=_CTX_ISSUE,
    )
    assert out is not None
    assert out["category"] == "warn"
    assert "couldn't reproduce" in out["text"]
    assert "#101" in out["text"]


def test_repro_below_threshold_with_spaces_still_works():
    out = narrate(
        run_id=42, stage="reproduce", level="warn",
        message="confidence below threshold; skipping", ctx=_CTX_ISSUE,
    )
    assert out is not None
    assert out["category"] == "warn"
    assert "couldn't reproduce" in out["text"]
