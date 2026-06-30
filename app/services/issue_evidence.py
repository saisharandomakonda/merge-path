"""Safe issue evidence collection.

This is deliberately conservative. It reads local repo files, fetches GitHub
file contents only for likely candidates, and runs only lightweight checks.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import settings
from app.db.models import Issue, Repository
from app.log_bus import emit_log
from app.sandbox.runner import run as run_command
from app.services.github_client import GitHubClient

_FILE_REF_RE = re.compile(
    r"(?P<path>(?:[\w.-]+/)*[\w.-]+\.(?:py|js|jsx|ts|tsx|go|rs|java|rb|php|cs|md|rst|txt|json|yaml|yml|toml))"
    r"(?::(?P<symbol>[A-Za-z_][A-Za-z0-9_]*))?"
)
_CODE_SPAN_RE = re.compile(r"`([^`]{2,120})`")
_SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".next", "target", ".venv", "venv", "__pycache__"}
_SEARCH_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".md", ".rst", ".json", ".yaml", ".yml", ".toml"}
_STOPWORDS = {
    "with",
    "from",
    "this",
    "that",
    "when",
    "then",
    "expected",
    "actual",
    "error",
    "issue",
    "steps",
    "reproduce",
}


def _repo_path(repo: Repository) -> Path:
    return settings.repos_dir / str(repo.id)


def _has_files(path: Path) -> bool:
    return path.exists() and any(path.iterdir())


def _ensure_local_repo(repo: Repository, run_id: int) -> tuple[Path | None, dict[str, Any]]:
    target = _repo_path(repo)
    if _has_files(target):
        return target, {"available": True, "path": str(target), "source": "existing_workspace"}
    if shutil.which("git") is None:
        return None, {"available": False, "path": str(target), "reason": "git_not_found"}

    target.parent.mkdir(parents=True, exist_ok=True)
    for source, url in (("fork", repo.fork_url), ("upstream", repo.upstream_url)):
        shutil.rmtree(target, ignore_errors=True)
        cmd = ["git", "clone", "--depth", "1", url, str(target)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        except Exception as exc:
            emit_log(run_id, "warn", f"evidence clone failed from {source}: {exc}", stage="investigate_issue")
            continue
        if proc.returncode == 0 and _has_files(target):
            return target, {"available": True, "path": str(target), "source": f"cloned_{source}"}
        emit_log(run_id, "warn", f"evidence clone failed from {source}: {proc.stderr[:160]}", stage="investigate_issue")
    return None, {"available": False, "path": str(target), "reason": "clone_failed"}


def _extract_file_refs(text: str, issue: Issue) -> list[str]:
    refs: list[str] = []
    repro_checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    file_hint = repro_checks.get("file_hint")
    if isinstance(file_hint, str):
        match = _FILE_REF_RE.search(file_hint)
        if match:
            refs.append(match.group("path"))
    for match in _FILE_REF_RE.finditer(text):
        path = match.group("path").strip("./")
        if path not in refs:
            refs.append(path)
    for span in _CODE_SPAN_RE.findall(text):
        match = _FILE_REF_RE.search(span)
        if match:
            path = match.group("path").strip("./")
            if path not in refs:
                refs.append(path)
    return refs[:12]


def _search_terms(issue: Issue, body: str) -> list[str]:
    chunks = [issue.title or "", body[:2_000]]
    terms: list[str] = []
    for chunk in chunks:
        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", chunk):
            low = token.lower()
            if low not in _STOPWORDS and low not in terms:
                terms.append(low)
    return terms[:12]


def _walk_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.suffix.lower() in _SEARCH_EXTS:
                files.append(path)
            if len(files) >= 1_000:
                return files
    return files


def _read_text(path: Path, max_bytes: int = 160_000) -> str | None:
    try:
        if path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _excerpt(content: str, terms: list[str]) -> str:
    low = content.lower()
    positions = [low.find(term.lower()) for term in terms if term and low.find(term.lower()) >= 0]
    pos = min(positions) if positions else 0
    start = max(0, pos - 450)
    end = min(len(content), pos + 900)
    return content[start:end].strip()


def _score_file(rel: str, content: str | None, refs: list[str], terms: list[str]) -> tuple[int, list[str]]:
    score = 0
    matched: list[str] = []
    rel_low = rel.lower()
    basenames = {Path(ref).name.lower() for ref in refs}
    if rel_low in {ref.lower() for ref in refs}:
        score += 20
        matched.append("exact_file_ref")
    if Path(rel).name.lower() in basenames:
        score += 10
        matched.append("basename_ref")
    for term in terms:
        if term in rel_low:
            score += 3
            matched.append(f"path:{term}")
        elif content and term in content.lower():
            score += 1
            if len(matched) < 8:
                matched.append(f"content:{term}")
    return score, matched


def _github_file_excerpt(gh: GitHubClient, full_name: str, path: str, terms: list[str]) -> dict[str, Any] | None:
    content = gh.get_file(full_name, path)
    if not content:
        return None
    return {
        "path": path,
        "score": 12,
        "matched_terms": ["github_file_ref"],
        "excerpt": _excerpt(content, terms),
        "source": "github_file",
    }


def _candidate_files(
    root: Path | None,
    gh: GitHubClient,
    full_name: str,
    refs: list[str],
    terms: list[str],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    if root:
        for path in _walk_files(root):
            rel = path.relative_to(root).as_posix()
            content = _read_text(path)
            score, matched = _score_file(rel, content, refs, terms)
            if score <= 0:
                continue
            seen.add(rel.lower())
            candidates.append(
                {
                    "path": rel,
                    "score": score,
                    "matched_terms": matched[:8],
                    "excerpt": _excerpt(content or "", terms) if content else "",
                    "source": "local_workspace",
                }
            )
    for ref in refs:
        if ref.lower() in seen:
            continue
        fetched = _github_file_excerpt(gh, full_name, ref, terms)
        if fetched:
            candidates.append(fetched)
            seen.add(ref.lower())
    return sorted(candidates, key=lambda item: item["score"], reverse=True)[:6]


def _command_attempts(root: Path | None, repo: Repository, candidate_files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    if not root:
        return [], ["local_repo_unavailable"]

    attempts: list[dict[str, Any]] = []
    skipped: list[str] = []
    if (root / ".git").exists():
        result = run_command("git rev-parse --short HEAD", cwd=root, timeout=15)
        attempts.append(
            {
                "command": result.command,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "stdout": result.stdout[:500],
                "stderr": result.stderr[:500],
                "duration_seconds": round(result.duration_seconds, 2),
            }
        )

    primary = ((repo.profile.primary_language if repo.profile else None) or repo.language or "").lower()
    has_python_candidate = primary == "python" or any(item["path"].endswith(".py") for item in candidate_files)
    has_tests = bool(repo.scan and repo.scan.test_files)
    if has_python_candidate and has_tests:
        result = run_command("python -m pytest --collect-only -q", cwd=root, timeout=45)
        attempts.append(
            {
                "command": result.command,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "stdout": result.stdout[:1_200],
                "stderr": result.stderr[:1_200],
                "duration_seconds": round(result.duration_seconds, 2),
            }
        )
    else:
        skipped.append("no_safe_language_specific_check")
    return attempts, skipped


def _strength(candidate_files: list[dict[str, Any]], attempts: list[dict[str, Any]]) -> tuple[float, str]:
    score = 0.0
    if candidate_files:
        score += 0.45
    if any("exact_file_ref" in item.get("matched_terms", []) for item in candidate_files):
        score += 0.2
    if any(attempt["exit_code"] == 0 for attempt in attempts):
        score += 0.2
    if len(candidate_files) >= 2:
        score += 0.1
    score = min(round(score, 2), 1.0)
    if score >= 0.75:
        return score, "strong"
    if score >= 0.45:
        return score, "partial"
    return score, "weak"


def collect(
    repo: Repository,
    issue: Issue,
    *,
    gh: GitHubClient,
    issue_body: str,
    comments: list[dict[str, Any]],
    run_id: int,
) -> dict[str, Any]:
    root, local_repo = _ensure_local_repo(repo, run_id)
    thread_text = issue_body + "\n" + "\n".join(str(comment.get("body") or "") for comment in comments[:10])
    refs = _extract_file_refs(thread_text, issue)
    terms = _search_terms(issue, thread_text)
    full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
    files = _candidate_files(root, gh, full_name, refs, terms)
    attempts, skipped = _command_attempts(root, repo, files)
    strength_score, strength = _strength(files, attempts)
    return {
        "local_repo": local_repo,
        "file_refs": refs,
        "search_terms": terms,
        "candidate_files": files,
        "command_attempts": attempts,
        "skipped_commands": skipped,
        "strength_score": strength_score,
        "strength": strength,
        "summary": (
            f"{strength} evidence: {len(files)} candidate file(s), "
            f"{len(attempts)} command attempt(s)"
        ),
    }
