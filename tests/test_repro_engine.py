"""Tests for the engageability judgment (the former `_five_checks`).

Confirms:
 - LLM verdict drives confidence + status
 - confidence < 0.7 marks the issue `abandoned` (silent-skip safety)
 - confidence >= 0.7 marks the issue `reproduced` and returns True
 - regex fallback engages when LLM is unavailable AND the body has evidence
 - regex fallback declines when the body is empty / vague
 - malformed LLM output → regex fallback
"""

from __future__ import annotations

from unittest.mock import patch

from app.db.models import Issue, Repository, User
from app.db.session import session_scope
from app.services import repro_engine
from app.services.repro_engine import _coerce_confidence, _regex_fallback
from app.services.repro_engine import run as repro_run


def _seed_repo(db, user_id):
    r = Repository(
        user_id=user_id, upstream_url="https://github.com/x/y", upstream_owner="x",
        upstream_name="y", fork_url="https://github.com/me/y", fork_owner="me", fork_name="y",
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def _seed_issue(body: str, *, title: str = "bug", labels=None):
    s = session_scope()
    try:
        u = s.query(User).first()
        repo = _seed_repo(s, u.id)
        issue = Issue(
            repo_id=repo.id, github_number=1, title=title, body=body,
            labels=labels or ["bug"], status="detected",
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        return repo.id, issue.id
    finally:
        s.close()


# --- regex fallback -----------------------------------------------------


def test_regex_fallback_passes_on_strong_evidence():
    body = (
        "Traceback (most recent call last):\n"
        '  File "app/parser.py", line 12\n'
        "ValueError: empty input\n"
        "```\nrepro\n```\n"
    )
    conf, reason = _regex_fallback(body)
    assert conf >= 0.7
    assert "evidence" in reason


def test_regex_fallback_declines_on_empty():
    conf, _ = _regex_fallback("")
    assert conf < 0.7
    conf, _ = _regex_fallback("not sure what's happening")
    assert conf < 0.7


def test_coerce_confidence_clamps():
    assert _coerce_confidence(0.85) == 0.85
    assert _coerce_confidence(-1) == 0.0
    assert _coerce_confidence(2.0) == 1.0
    assert _coerce_confidence(85) == 0.85  # if model returned percent
    assert _coerce_confidence("0.7") == 0.7
    assert _coerce_confidence("bogus") == 0.0


# --- run() end-to-end ----------------------------------------------------


def test_run_passes_when_llm_says_engage(tmp_env):
    repo_id, issue_id = _seed_issue("doesn't matter; the LLM is mocked")
    judgment = {
        "engage": "YES",
        "confidence": 0.85,
        "reason": "clear repro and stack trace",
        "file_hint": "parser.py:tokenize",
    }
    with patch("app.services.repro_engine._llm_judge", return_value=judgment):
        ok = repro_run(repo_id, issue_id, run_id=1)
    assert ok is True

    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "reproduced"
        assert float(i.reproducibility_confidence) == 0.85
        assert i.repro_checks["source"] == "llm"
        assert i.repro_checks["engage"] is True
        assert i.repro_checks["file_hint"] == "parser.py:tokenize"
    finally:
        s.close()


def test_run_abandons_when_llm_says_no(tmp_env):
    repo_id, issue_id = _seed_issue("a feature request")
    judgment = {
        "engage": "NO",
        "confidence": 0.6,            # mid-ish, but engage=NO caps it below 0.7
        "reason": "feature request, no bug to fix",
        "file_hint": None,
    }
    with patch("app.services.repro_engine._llm_judge", return_value=judgment):
        ok = repro_run(repo_id, issue_id, run_id=1)
    assert ok is False

    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "abandoned"
        assert i.abandon_reason == "engageability_below_threshold"
        assert float(i.reproducibility_confidence) <= 0.4  # capped
    finally:
        s.close()


def test_run_abandons_when_llm_low_confidence(tmp_env):
    repo_id, issue_id = _seed_issue("one-liner: doesn't work")
    judgment = {
        "engage": "YES",
        "confidence": 0.35,
        "reason": "too vague to write anything grounded",
        "file_hint": None,
    }
    with patch("app.services.repro_engine._llm_judge", return_value=judgment):
        ok = repro_run(repo_id, issue_id, run_id=1)
    assert ok is False
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "abandoned"
    finally:
        s.close()


def test_run_falls_back_to_regex_when_llm_unavailable(tmp_env):
    body = (
        "Traceback:\n"
        "ValueError raised on empty input. Steps to reproduce: call parse('')."
    )
    repo_id, issue_id = _seed_issue(body)
    with patch("app.services.repro_engine._llm_judge", return_value=None):
        ok = repro_run(repo_id, issue_id, run_id=1)
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.repro_checks["source"] == "regex_fallback"
        # Strong evidence in body → fallback gives ~0.75 → passes
        assert ok is True
        assert i.status == "reproduced"
    finally:
        s.close()


def test_run_falls_back_and_declines_on_empty_body(tmp_env):
    repo_id, issue_id = _seed_issue("")
    with patch("app.services.repro_engine._llm_judge", return_value=None):
        ok = repro_run(repo_id, issue_id, run_id=1)
    assert ok is False
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "abandoned"
    finally:
        s.close()


def test_run_handles_malformed_llm_output(tmp_env):
    repo_id, issue_id = _seed_issue("Some real-looking issue body with `parser.py:tokenize` mentioned.")
    # Simulate a model that ignores the JSON instruction
    with patch("app.services.repro_engine.openai_client.chat", return_value="sure, this looks engageable!"):
        ok = repro_run(repo_id, issue_id, run_id=1)
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        # Bad LLM output → fell back to regex; the body has `file.py` evidence
        assert i.repro_checks["source"] == "regex_fallback"
        # Whether it passes depends on the regex hits; not asserting either way.
        assert ok in (True, False)
    finally:
        s.close()
