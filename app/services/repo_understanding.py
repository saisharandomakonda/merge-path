"""Repository understanding synthesis.

This is a system-readable repo dossier generated from onboarding artifacts. The
Markdown is a review surface; automation should consume the structured payload.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from app.db.models import Issue, Repository, RepositoryHealthSignal, RepositoryUnderstanding, User
from app.db.session import session_scope
from app.log_bus import emit_log
from app.services.github_client import GitHubClient

_POLICY_FILE_PATHS = [
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    ".github/CODE_OF_CONDUCT.md",
    "SECURITY.md",
    ".github/SECURITY.md",
    "LICENSE",
    "LICENSE.md",
    "PULL_REQUEST_TEMPLATE.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md",
]


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _latest_health(db, repo_id: int) -> RepositoryHealthSignal | None:
    return (
        db.query(RepositoryHealthSignal)
        .filter(RepositoryHealthSignal.repo_id == repo_id)
        .order_by(RepositoryHealthSignal.fetched_at.desc())
        .first()
    )


def _policy_files(gh: GitHubClient, full_name: str) -> dict[str, Any]:
    present: list[str] = []
    excerpts: dict[str, str] = {}
    for path in _POLICY_FILE_PATHS:
        content = gh.get_file(full_name, path)
        if content:
            present.append(path)
            excerpts[path] = content[:2_000]
    return {"present": present, "excerpts": excerpts}


def _issue_landscape(issues: list[Issue]) -> dict[str, Any]:
    labels: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    verdicts: Counter[str] = Counter()
    for issue in issues:
        statuses[issue.status or "unknown"] += 1
        verdicts[issue.eligibility_verdict or "unknown"] += 1
        labels.update(str(label) for label in _list(issue.labels))

    top_issues = sorted(
        issues,
        key=lambda issue: issue.score or 0,
        reverse=True,
    )[:10]

    return {
        "total_detected": len(issues),
        "by_status": dict(statuses),
        "by_eligibility": dict(verdicts),
        "top_labels": labels.most_common(10),
        "top_candidates": [
            {
                "number": issue.github_number,
                "title": issue.title,
                "score": issue.score,
                "eligibility_verdict": issue.eligibility_verdict,
                "labels": _list(issue.labels),
            }
            for issue in top_issues
        ],
    }


def _risk_flags(payload: dict[str, Any]) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    policy_present = set(payload["contribution_policy"]["files_present"])
    commands = payload["commands"]
    health = payload["health"]
    pr_culture = payload["pr_culture"]

    if not any("CONTRIBUTING" in path for path in policy_present):
        flags.append({"code": "missing_contributing", "severity": "medium"})
    if not commands["test"]:
        flags.append({"code": "no_test_command_detected", "severity": "high"})
    if health.get("verdict") in {"weak", "stale"}:
        flags.append({"code": "repo_health_not_alive", "severity": "medium"})
    if not pr_culture.get("sample_size"):
        flags.append({"code": "no_pr_pattern_sample", "severity": "medium"})
    if payload["code_map"].get("total_files") is None:
        flags.append({"code": "missing_code_map", "severity": "medium"})
    return flags


def _confidence(payload: dict[str, Any]) -> float:
    checks = [
        bool(payload["identity"].get("summary")),
        bool(payload["contribution_policy"]["files_present"]),
        bool(payload["commands"]["install"] or payload["commands"]["test"]),
        bool(payload["code_map"].get("total_files")),
        bool(payload["pr_culture"].get("sample_size")),
        bool(payload["issue_landscape"].get("total_detected")),
    ]
    return round(sum(1 for check in checks if check) / len(checks), 2)


def _markdown(payload: dict[str, Any]) -> str:
    identity = payload["identity"]
    commands = payload["commands"]
    policy = payload["contribution_policy"]
    issues = payload["issue_landscape"]
    risks = payload["risk_flags"]

    lines = [
        f"# Repo Understanding: {identity['full_name']}",
        "",
        "## Snapshot",
        f"- Summary: {identity.get('summary') or 'Unknown'}",
        f"- Primary language: {identity.get('primary_language') or identity.get('language') or 'Unknown'}",
        f"- Stars: {identity.get('stars') if identity.get('stars') is not None else 'Unknown'}",
        f"- Health: {payload['health'].get('verdict') or 'Unknown'} ({payload['health'].get('score')})",
        f"- Confidence: {payload['confidence']}",
        "",
        "## Contribution Policy",
        f"- Files found: {', '.join(policy['files_present']) if policy['files_present'] else 'None detected'}",
        f"- Contributing rules: {'present' if policy.get('contributing_excerpt') else 'not detected'}",
        "",
        "## Commands",
        f"- Install: {', '.join(commands['install']) if commands['install'] else 'None detected'}",
        f"- Test: {', '.join(commands['test']) if commands['test'] else 'None detected'}",
        f"- Lint: {', '.join(commands['lint']) if commands['lint'] else 'None detected'}",
        f"- Build: {', '.join(commands['build']) if commands['build'] else 'None detected'}",
        "",
        "## Issue Landscape",
        f"- Total detected: {issues['total_detected']}",
        f"- Eligibility: {issues['by_eligibility']}",
        f"- Top labels: {issues['top_labels']}",
        "",
        "## PR Culture",
        f"- Sample size: {payload['pr_culture'].get('sample_size') or 0}",
        f"- Title pattern: {payload['pr_culture'].get('title_pattern') or 'Unknown'}",
        f"- Tests common: {payload['pr_culture'].get('test_required')}",
        f"- Docs common: {payload['pr_culture'].get('docs_required')}",
        "",
        "## Risk Flags",
    ]
    if risks:
        lines.extend(f"- {flag['severity']}: {flag['code']}" for flag in risks)
    else:
        lines.append("- None detected")
    return "\n".join(lines) + "\n"


def _build_payload(
    repo: Repository,
    latest_health: RepositoryHealthSignal | None,
    policy_files: dict[str, Any],
    issues: list[Issue],
) -> dict[str, Any]:
    profile = repo.profile
    scan = repo.scan
    pr_patterns = repo.pr_patterns

    payload: dict[str, Any] = {
        "schema_version": 1,
        "identity": {
            "repo_id": repo.id,
            "full_name": f"{repo.upstream_owner}/{repo.upstream_name}",
            "upstream_url": repo.upstream_url,
            "default_branch": repo.upstream_default_branch,
            "owner": repo.upstream_owner,
            "language": repo.language,
            "stars": repo.stars,
            "summary": profile.summary if profile else None,
            "primary_language": profile.primary_language if profile else None,
            "tech_stack": _list(profile.tech_stack if profile else None),
        },
        "maintainers": {
            "known_owner": repo.upstream_owner,
            "known_reviewers": [],
            "confidence": 0.35,
            "note": "Only repository owner is known in v1; richer maintainer inference belongs in issue investigation.",
        },
        "health": {
            "score": repo.health_score,
            "verdict": repo.health_verdict,
            "last_commit_at": latest_health.last_commit_at.isoformat() if latest_health and latest_health.last_commit_at else None,
            "merged_pr_count_30d": latest_health.merged_pr_count_30d if latest_health else None,
            "median_review_hours": _float(latest_health.median_review_hours if latest_health else None),
            "external_merge_rate": _float(latest_health.external_merge_rate if latest_health else None),
            "ci_pass_rate": _float(latest_health.ci_pass_rate if latest_health else None),
        },
        "contribution_policy": {
            "files_present": policy_files["present"],
            "file_excerpts": policy_files["excerpts"],
            "contributing_excerpt": (profile.contributing_rules or "")[:2_000] if profile and profile.contributing_rules else None,
            "pr_before_issue_allowed": None,
            "unsolicited_pr_risk": "unknown",
        },
        "commands": {
            "install": _list(profile.install_commands if profile else None),
            "test": _list(profile.test_commands if profile else None),
            "lint": _list(profile.lint_commands if profile else None),
            "build": _list(profile.build_commands if profile else None),
            "run": _list(profile.run_commands if profile else None),
            "prerequisites": _list(profile.prerequisites if profile else None),
        },
        "code_map": {
            "total_files": scan.total_files if scan else None,
            "entrypoints": _list(scan.entrypoints if scan else None),
            "source_dirs": _list(scan.source_dirs if scan else None),
            "test_files": _list(scan.test_files if scan else None)[:20],
            "config_files": _list(scan.config_files if scan else None),
        },
        "pr_culture": {
            "sample_size": pr_patterns.sample_size if pr_patterns else None,
            "avg_files_changed": _float(pr_patterns.avg_files_changed if pr_patterns else None),
            "avg_loc_changed": _float(pr_patterns.avg_loc_changed if pr_patterns else None),
            "pct_with_tests": _float(pr_patterns.pct_with_tests if pr_patterns else None),
            "pct_with_docs": _float(pr_patterns.pct_with_docs if pr_patterns else None),
            "common_labels": _list(pr_patterns.common_labels if pr_patterns else None),
            "title_pattern": pr_patterns.title_pattern if pr_patterns else None,
            "median_review_hours": _float(pr_patterns.median_review_hours if pr_patterns else None),
            "test_required": pr_patterns.test_required if pr_patterns else None,
            "docs_required": pr_patterns.docs_required if pr_patterns else None,
            "sample_pr_numbers": _list(pr_patterns.sample_pr_numbers if pr_patterns else None),
        },
        "issue_landscape": _issue_landscape(issues),
    }
    payload["risk_flags"] = _risk_flags(payload)
    payload["confidence"] = _confidence(payload)
    return payload


def build(repo_id: int, run_id: int) -> None:
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo:
            return
        user = db.query(User).filter(User.id == repo.user_id).first()
        gh = GitHubClient.for_user(user)
        full_name = f"{repo.upstream_owner}/{repo.upstream_name}"
        policy_files = _policy_files(gh, full_name)
        try:
            from app.services.repo_rules import sync_repo_rules

            sync_repo_rules(db, repo, gh)
        except Exception as exc:  # rules sync must never fail onboarding
            emit_log(run_id, "warn", f"repo rules sync failed: {type(exc).__name__}")
        latest_health = _latest_health(db, repo.id)
        issues = db.query(Issue).filter(Issue.repo_id == repo.id).all()

        payload = _build_payload(repo, latest_health, policy_files, issues)
        payload["generated_at"] = datetime.now(UTC).isoformat()

        existing = (
            db.query(RepositoryUnderstanding)
            .filter(RepositoryUnderstanding.repo_id == repo.id)
            .first()
        )
        if existing is None:
            existing = RepositoryUnderstanding(repo_id=repo.id)
            db.add(existing)
        existing.structured = payload
        existing.markdown_summary = _markdown(payload)
        existing.source_manifest = {
            "sources": [
                "repositories",
                "repository_profile",
                "repository_scan",
                "repository_pr_patterns",
                "repository_health_signals",
                "issues",
                "github_policy_files",
            ],
            "github_policy_files": policy_files["present"],
        }
        existing.confidence = payload["confidence"]
        db.commit()
        emit_log(
            run_id,
            "info",
            f"repo understanding: confidence={payload['confidence']} risks={len(payload['risk_flags'])}",
            stage="build_repo_understanding",
        )
    finally:
        db.close()
