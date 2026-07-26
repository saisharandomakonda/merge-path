"""Layer 4: claims are confirmed against a real checkout, or left unverified."""

from __future__ import annotations

from app.services.repro_verifier import (
    build_verification,
    verify_code_diagnosis,
    verify_reproduction,
)


def _tree(tmp_path):
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "parser.py").write_text(
        "def tokenize(source):\n"
        "    if source is None:\n"
        "        raise ValueError('empty source')\n"
        "    return source.split()\n"
    )
    return tmp_path


def test_verified_when_file_and_symbol_both_exist(tmp_path):
    root = _tree(tmp_path)
    text = "Crash in `app/parser.py` — the `tokenize` function raises on None."
    result = verify_code_diagnosis(root, text)
    assert result["verified_code_diagnosis"] is True
    assert result["confirmed"][0]["symbols_found"] == ["tokenize"]


def test_not_verified_when_file_missing(tmp_path):
    root = _tree(tmp_path)
    result = verify_code_diagnosis(root, "See `app/nowhere.py` and `tokenize`.")
    assert result["verified_code_diagnosis"] is False
    assert result["confirmed"] == []


def test_not_verified_when_symbol_absent_from_real_file(tmp_path):
    """A real file plus an invented symbol must NOT count as verified."""
    root = _tree(tmp_path)
    result = verify_code_diagnosis(root, "Bug in `app/parser.py` inside `nonexistent_helper`.")
    assert result["verified_code_diagnosis"] is False
    assert result["confirmed"][0]["symbols_found"] == []


def test_reproduction_matches_expected_marker(tmp_path):
    root = _tree(tmp_path)
    result = verify_reproduction(
        root,
        "python -c \"import sys; sys.stderr.write('ValueError: empty source'); sys.exit(1)\"",
        expect="ValueError",
    )
    assert result["verified_reproduction"] is True
    assert result["exit_code"] == 1


def test_reproduction_not_claimed_when_command_succeeds(tmp_path):
    root = _tree(tmp_path)
    result = verify_reproduction(root, "python -c \"pass\"", expect="ValueError")
    assert result["verified_reproduction"] is False


def test_build_verification_reports_public_value(tmp_path):
    root = _tree(tmp_path)
    checks = build_verification(
        root,
        issue_text="`app/parser.py` — `tokenize` breaks.",
        upstream_commit_sha="b" * 40,
    )
    assert checks["verified_code_diagnosis"] is True
    assert checks["verified_reproduction"] is False
    assert checks["public_value"] == "verified_code_diagnosis"
    assert checks["upstream_commit_sha"] == "b" * 40
    assert "source" not in checks  # must not clobber engageability source


def test_unverifiable_issue_leaves_gate_closed(tmp_path):
    root = _tree(tmp_path)
    checks = build_verification(root, issue_text="It just doesn't work.")
    assert checks["verified_code_diagnosis"] is False
    assert checks["public_value"] == "internal_analysis_only"
