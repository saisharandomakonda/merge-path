from __future__ import annotations

from app.services.issue_scorer import _score_issue


def _make(**over):
    base = {
        "title": "Empty input crashes parser",
        "body": (
            "## Steps to reproduce\n```python\nparse('')\n```\n"
            "Expected: clean exit\n"
            "Actual: ValueError\n"
            "Traceback (most recent call last):\n  File \"app/parser.py\", line 12\n"
            * 2  # bulk it up
        ),
        "labels": [{"name": "bug"}],
        "comments": 2,
        "created_at": "2026-04-30T00:00:00Z",
        "state": "open",
    }
    base.update(over)
    return base


def test_eligible_high_score():
    score, breakdown, filt = _score_issue(_make(), merged_recently=True)
    assert filt is None
    assert score >= 60
    assert "reproducible" in breakdown


def test_filtered_when_ui_label():
    out = _score_issue(_make(labels=[{"name": "ui"}], body="this is a CSS layout bug on mobile"),
                       merged_recently=False)
    assert out[2] == "ui_or_visual"


def test_filtered_banned_label():
    out = _score_issue(_make(labels=[{"name": "wontfix"}]), merged_recently=False)
    assert out[2] == "banned_label"


def test_filtered_thin_body():
    out = _score_issue(_make(body="too short"), merged_recently=False)
    assert out[2] == "body_too_thin"


def test_filtered_paid_service():
    """Legacy behaviour: outside volume mode the body is scanned too."""
    from app.config import settings

    body = "needs aws credentials and a stripe key to reproduce, see steps to reproduce. " * 5
    original = settings.volume_mode
    settings.volume_mode = False
    try:
        out = _score_issue(_make(body=body), merged_recently=False)
    finally:
        settings.volume_mode = original
    assert out[2] == "needs_paid_service"


def test_volume_mode_keeps_issues_that_merely_mention_a_paid_service():
    """A real bug that name-drops AWS in its body is still a real bug.

    Body-wide hint matching rejected the large majority of freshly indexed
    issues (1,190 of 1,480 on 2026-08-01), starving the pipeline.
    """
    from app.config import settings

    body = "crash when uploading to aws s3, steps to reproduce below with a traceback. " * 5
    original = settings.volume_mode
    settings.volume_mode = True
    try:
        out = _score_issue(_make(body=body), merged_recently=False)
    finally:
        settings.volume_mode = original
    assert out[2] is None

    # ...but the title still gates it: an issue *about* AWS setup is out.
    settings.volume_mode = True
    try:
        titled = _score_issue(_make(title="aws credentials setup", body=body), merged_recently=False)
    finally:
        settings.volume_mode = original
    assert titled[2] == "needs_paid_service"
