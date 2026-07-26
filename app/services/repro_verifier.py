"""Turn an LLM opinion into verifiable evidence (architecture layer ④).

The gate in ``engagement_policy.public_comment_value_gate`` refuses public
action unless ``verified_reproduction`` or ``verified_code_diagnosis`` is
recorded — but until now nothing produced either flag, so the gate was
permanently shut.  This module produces them honestly:

* **verified_code_diagnosis** — the claimed symbol really exists at the claimed
  path in the cloned upstream tree at a known commit.  Proven by reading the
  checkout, never by asking a model.
* **verified_reproduction** — a repository command was executed in the sandbox
  and its observed failure matches the issue's claim.

Anything we could not confirm is recorded as unverified.  A miss must leave the
gate closed rather than degrade into a guess: that degradation is exactly what
produced 807 comments and zero pull requests.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.sandbox import runner
from app.utils.logging import get_logger

_log = get_logger(__name__)

VERIFIER_VERSION = "repro-verifier-v1"

# Source paths as issues actually write them: inline (`core/paths.py:85`), inside
# a traceback, or bare in prose. A trailing `:123` line reference is common and
# must not stop the match — that omission made the verifier find nothing.
_SOURCE_EXT = r"(?:py|js|ts|tsx|jsx|go|rs|java|rb|c|cc|cpp|h)"
_PATH_REF = re.compile(rf"(?<![\w/])((?:[\w.\-]+/)*[\w.\-]+\.{_SOURCE_EXT})(?::\d+)?\b")
_SYMBOL_REF = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)(?:\(\))?`")
_MAX_FILES_SCANNED = 400


def _candidate_paths(text: str) -> list[str]:
    """Source paths referenced anywhere in the issue text.

    Scans prose, inline code, and fenced blocks alike: tracebacks are where the
    most reliable references live, and they are never backtick-quoted.
    """
    seen: list[str] = []
    for match in _PATH_REF.finditer(text or ""):
        value = match.group(1)
        if value not in seen:
            seen.append(value)
    return seen[:12]


def _candidate_symbols(text: str) -> list[str]:
    seen: list[str] = []
    for match in _SYMBOL_REF.finditer(text or ""):
        value = match.group(1)
        if len(value) >= 4 and value not in seen and "." not in value:
            seen.append(value)
    return seen[:10]


def _resolve_in_tree(root: Path, rel: str) -> Path | None:
    """Find a referenced path in the checkout, tolerating partial paths."""
    direct = root / rel
    if direct.is_file():
        return direct
    tail = Path(rel).name
    scanned = 0
    for candidate in root.rglob(tail):
        scanned += 1
        if scanned > _MAX_FILES_SCANNED:
            break
        if candidate.is_file() and str(candidate).endswith(rel.lstrip("./")):
            return candidate
    return None


def verify_code_diagnosis(root: Path, issue_text: str) -> dict[str, Any]:
    """Confirm the issue's code references exist in the checkout.

    Returns a structured claim record. ``verified`` is True only when at least
    one referenced file exists AND a referenced symbol is present inside it —
    that pairing is what makes the diagnosis checkable rather than plausible.
    """
    paths = _candidate_paths(issue_text)
    symbols = _candidate_symbols(issue_text)
    confirmed: list[dict[str, Any]] = []

    for rel in paths:
        resolved = _resolve_in_tree(root, rel)
        if resolved is None:
            continue
        try:
            content = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found = [s for s in symbols if s in content]
        confirmed.append(
            {
                "path": rel,
                "resolved": str(resolved.relative_to(root)),
                "symbols_found": found,
                "lines": content.count("\n") + 1,
            }
        )

    verified = any(c["symbols_found"] for c in confirmed)
    return {
        "verifier_version": VERIFIER_VERSION,
        "verified_code_diagnosis": verified,
        "paths_claimed": paths,
        "symbols_claimed": symbols,
        "confirmed": confirmed,
        "checked_at": datetime.now(UTC).isoformat(),
    }


def verify_reproduction(
    root: Path, command: str, *, expect: str | None = None, timeout: int = 300
) -> dict[str, Any]:
    """Run one repository command and judge whether it shows the claimed failure.

    ``expect`` is a substring the issue says should appear (an exception name,
    an error string).  Without it, a non-zero exit alone counts as reproduced,
    since the command was asserted to fail.
    """
    result = runner.run(command, cwd=root, timeout=timeout)
    output = f"{result.stdout}\n{result.stderr}"
    if expect:
        matched = expect.lower() in output.lower()
    else:
        matched = result.exit_code != 0
    return {
        "verifier_version": VERIFIER_VERSION,
        "verified_reproduction": bool(matched),
        "command": command,
        "exit_code": result.exit_code,
        "expected_marker": expect,
        "output_excerpt": output.strip()[-800:],
        "checked_at": datetime.now(UTC).isoformat(),
    }


def build_verification(
    root: Path,
    *,
    issue_text: str,
    upstream_commit_sha: str | None = None,
    repro_command: str | None = None,
    expect_marker: str | None = None,
) -> dict[str, Any]:
    """Full verification pass: diagnosis always, reproduction when a command exists.

    The returned mapping is merged into ``Issue.repro_checks`` so the existing
    public-value gate reads real flags instead of never seeing them set.
    """
    diagnosis = verify_code_diagnosis(root, issue_text)
    checks: dict[str, Any] = {
        # Deliberately not "source": that key carries the engageability
        # judgment's origin and downstream code keys off it.
        "verifier_source": VERIFIER_VERSION,
        "verified_code_diagnosis": diagnosis["verified_code_diagnosis"],
        "diagnosis": diagnosis,
    }
    if upstream_commit_sha:
        checks["upstream_commit_sha"] = upstream_commit_sha

    if repro_command:
        try:
            repro = verify_reproduction(root, repro_command, expect=expect_marker)
        except Exception as exc:  # a failed attempt must not fake success
            _log.warning("reproduction attempt errored: %s", exc)
            repro = {
                "verified_reproduction": False,
                "command": repro_command,
                "error": type(exc).__name__,
            }
        checks["verified_reproduction"] = repro["verified_reproduction"]
        checks["reproduction"] = repro
    else:
        checks["verified_reproduction"] = False

    checks["public_value"] = (
        "verified_reproduction"
        if checks.get("verified_reproduction")
        else "verified_code_diagnosis"
        if checks.get("verified_code_diagnosis")
        else "internal_analysis_only"
    )
    return checks
