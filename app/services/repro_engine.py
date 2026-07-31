"""Engageability judgment (the former "reproduction engine").

The previous version was a regex 5-check looking for triple-backtick code,
stack traces, and cited file paths — most real bug reports failed it, so
every engagement run abandoned and zero comments were posted.

The right gate at this point in the pipeline is semantic: **given what's in
the issue (title + body + labels + recent comments), can a senior contributor
write a useful first-contact comment without making things up?** That's an
LLM call.

We keep the public API identical (``run(repo_id, issue_id, run_id) -> bool``)
and persist into the existing fields (``reproducibility_confidence``,
``reproduction_log``, ``repro_checks``) so downstream code is unchanged.
Confidence threshold stays at 0.7 — the LLM is calibrated to return values
in [0.0, 1.0]; we ask it to be honest about uncertainty.

Falls back to a conservative regex on no-LLM environments (tests, offline).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.db.models import Issue
from app.db.session import session_scope
from app.log_bus import emit_log
from app.services import openai_client

# Regex fallback used when no LLM is available (CI / tests / offline).
# More permissive than the old 5-check: we just look for ANY evidence that
# the issue body has enough material to engage with.
_EVIDENCE_RE = re.compile(
    r"(Traceback|Exception|Error|stack ?trace|expected|actual|reproduce|"
    r"steps to|when I |steps\s*:|how to|why is|fails? to|crashes?|hangs?|"
    r"```|`[^`]+\.[a-z]+`)",
    re.IGNORECASE,
)


_SYSTEM_PROMPT = (
    "You are evaluating whether a senior open-source contributor can write a "
    "useful, grounded first-contact comment on this GitHub issue WITHOUT making "
    "things up. Voice spec: build_docs/policies/engagement_voice.md.\n\n"
    "Reply with a single JSON object: {\"engage\": YES|NO, \"confidence\": 0.0-1.0, "
    "\"reason\": \"one short sentence\", \"file_hint\": \"file.ext:func\" or null}.\n\n"
    "Score HIGH (>=0.7) when the issue body gives ANY of:\n"
    "- a clear problem statement with expected vs actual behaviour\n"
    "- a stack trace, error message, or specific symptom\n"
    "- reproduction steps OR a code snippet\n"
    "- a cited file/function/config that's plausibly the cause\n"
    "- a maintainer comment narrowing scope\n\n"
    "Score LOW (<0.4) when:\n"
    "- the body is empty / one-line / pure prose with no symptom (\"doesn't work\")\n"
    "- the issue is a feature request, not a bug\n"
    "- the issue is asking a how-to / support question (no fix to offer)\n"
    "- the issue is too vague to write anything grounded\n\n"
    "Score MID (0.4-0.7) when there's some signal but you'd be guessing.\n"
    "Return STRICT JSON only — no preamble, no markdown fence."
)


def _llm_judge(title: str, body: str, labels: list[str] | None) -> dict[str, Any] | None:
    """Ask the LLM whether the issue is engageable. Returns parsed JSON or None."""
    label_part = f"\nLabels: {', '.join(labels)}" if labels else ""
    user = (
        f"Title: {title}{label_part}\n\nBody:\n{body[:6000] if body else '(empty)'}"
    )
    text = openai_client.chat(
        system=_SYSTEM_PROMPT,
        user=user,
        max_tokens=180,
        temperature=0.1,
        # Stub used in tests when no key is configured — engageable + grounded
        # so the rest of the pipeline can run.
        stub='{"engage":"YES","confidence":0.82,"reason":"clear repro and stack trace","file_hint":"parser.py:tokenize"}',
    )
    if not text:
        return None
    cleaned = text.strip()
    # Strip optional markdown fence (defensive — prompt says no fence)
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].lstrip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Sometimes the LLM still wraps things — try to extract the first {...}
        match = re.search(r"\{[^{}]*\}", cleaned)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    return data


def _coerce_confidence(raw: Any) -> float:
    """Normalize model output to [0.0, 1.0].

    Models occasionally return percentages (e.g. 85 for 0.85) instead of
    fractions. Treat values in the 10..100 range as percentages; clamp
    anything else above 1.0 to 1.0; clamp negatives to 0.0.
    """
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if v < 0:
        return 0.0
    if v <= 1:
        return round(v, 2)
    if 10 <= v <= 100:
        return round(v / 100.0, 2)
    return 1.0


def _regex_fallback(body: str | None) -> tuple[float, str]:
    """Used when no LLM client is available. Conservative."""
    text = body or ""
    hits = len(_EVIDENCE_RE.findall(text))
    if hits >= 3:
        return 0.75, f"regex-fallback: {hits} evidence hits"
    if hits >= 1:
        return 0.45, f"regex-fallback: {hits} evidence hit(s) (mid)"
    return 0.10, "regex-fallback: no evidence in body"


def _verify_against_checkout(db, issue, run_id: int) -> dict | None:
    """Confirm the issue's claims against the cloned upstream tree.

    Returns the verification block to merge into ``repro_checks``, or None when
    no checkout is available. Never raises into the pipeline: an unverifiable
    issue simply stays unverified.
    """
    from app.db.models import Repository
    from app.services.git_ops import ensure_clone
    from app.services.repro_verifier import build_verification

    try:
        repo = db.query(Repository).filter(Repository.id == issue.repo_id).first()
        if repo is None:
            return None
        root = ensure_clone(repo)
        if not (root / ".git").exists():
            return None
        sha = None
        head = (root / ".git" / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if head and not head.startswith("ref:"):
            sha = head
        else:
            from app.services.git_ops import _git

            code, out, _ = _git(root, "rev-parse", "HEAD")
            sha = out.strip() if code == 0 else None
        text = f"{issue.title or ''}\n\n{issue.body or ''}"
        result = build_verification(root, issue_text=text, upstream_commit_sha=sha)
        emit_log(
            run_id,
            "info",
            f"verification: {result.get('public_value')} "
            f"(diagnosis={result.get('verified_code_diagnosis')})",
            stage="reproduce",
        )
        return result
    except Exception as exc:
        emit_log(run_id, "warn", f"verification unavailable: {type(exc).__name__}", stage="reproduce")
        return None


def run(repo_id: int, issue_id: int, run_id: int) -> bool:
    """Decide whether this issue is engageable. Persists confidence + log.

    Returns True iff confidence >= settings.min_engageability_confidence
    (0.7 before volume mode). The engagement pipeline keys off this return
    value (see app/pipeline/orchestrator.py:_engagement_stage).
    """
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        if not issue:
            return False

        labels = issue.labels if isinstance(issue.labels, list) else None
        judgment = _llm_judge(issue.title or "", issue.body or "", labels)
        if judgment is not None:
            engage = str(judgment.get("engage", "")).upper().startswith("Y")
            confidence = _coerce_confidence(judgment.get("confidence", 0.0))
            reason = str(judgment.get("reason") or "")[:300]
            file_hint = judgment.get("file_hint")
            source = "llm"
            if not engage:
                # Cap confidence below threshold if model explicitly said NO
                confidence = min(confidence, 0.4)
        else:
            confidence, reason = _regex_fallback(issue.body)
            file_hint = None
            engage = confidence >= settings.min_engageability_confidence
            source = "regex_fallback"

        passes = confidence >= settings.min_engageability_confidence

        log = (
            f"engageability: source={source} engage={engage} "
            f"confidence={confidence} reason={reason!r} file_hint={file_hint!r}\n"
            f"verdict={'PASS' if passes else 'FAIL'}\n"
            f"checked_at={datetime.now(timezone.utc).isoformat()}"
        )
        checks: dict = {
            "source": source,
            "engage": bool(engage),
            "confidence": confidence,
            "reason": reason,
            "file_hint": file_hint,
        }
        # Layer 4: an LLM judgment is not evidence. Try to confirm the issue's
        # code references against the real checkout so the public-value gate
        # has something checkable to read; a failure here leaves it closed.
        verification = _verify_against_checkout(db, issue, run_id)
        if verification:
            checks.update(verification)
            log += f"\nverification={verification.get('public_value')}"
        issue.reproduction_log = log
        issue.repro_checks = checks
        issue.reproducibility_confidence = confidence
        if passes:
            issue.status = "reproduced"
        else:
            issue.status = "abandoned"
            issue.abandon_reason = "engageability_below_threshold"
        db.commit()

        emit_log(
            run_id,
            "info" if passes else "warn",
            f"engageability: {source} confidence={confidence} ({reason or 'no reason'})",
            stage="reproduce",
        )
        return passes
    finally:
        db.close()
