"""Pytest fixtures.

We set env vars at collection time (`pytest_configure`) so the import of
`app.config` produces the right Settings; we never reload modules at runtime.
Each test gets a fresh DB by truncating tables (much faster + safer than
reloading SQLAlchemy mappers).
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

_TMP_ROOT: Path | None = None


def pytest_configure(config) -> None:
    global _TMP_ROOT
    tmp_parent = Path("C:\\tmp") if os.name == "nt" and Path("C:\\tmp").exists() else Path(tempfile.gettempdir())
    _TMP_ROOT = Path(tempfile.mkdtemp(prefix="mergepath-tests-", dir=tmp_parent))
    db_path = _TMP_ROOT / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.resolve().as_posix()}"
    os.environ["REDIS_URL"] = "redis://127.0.0.1:0"  # forces fakeredis fallback
    os.environ["WORKDIR"] = str(_TMP_ROOT / "workspace")
    os.environ["OPENAI_API_KEY"] = ""
    os.environ["CODEX_API_KEY"] = ""
    os.environ["AI_TEXT_PROVIDER"] = "openai"
    os.environ["GITHUB_TOKEN"] = ""
    os.environ["GITHUB_WRITES_ENABLED"] = "false"
    os.environ["ENCRYPTION_KEY"] = ""
    os.environ["ENGAGEMENT_RESPONSE_DAYS"] = "10"
    os.environ["ENGAGEMENT_NUDGE_DAYS"] = "5"
    os.environ["AUTO_ENGAGE_AFTER_ONBOARDING"] = "true"
    os.environ["DISCUSSION_ENGAGER_ENABLED"] = "true"
    os.environ["MAX_OUTSTANDING_COMMENTS_PER_REPO"] = "2"
    os.environ["MAX_OUTSTANDING_COMMENTS_GLOBAL"] = "100"
    os.environ["COMMENT_GLOBAL_MIN_INTERVAL_MINUTES"] = "5"
    os.environ["OUTSTANDING_COMMENT_WINDOW_HOURS"] = "6"
    os.environ["STALE_ENGAGEMENT_RUN_HOURS"] = "6"

    # Run migrations once at session setup
    from app.seed import ensure_migrations
    ensure_migrations()


def pytest_unconfigure(config) -> None:
    if _TMP_ROOT and _TMP_ROOT.exists():
        shutil.rmtree(_TMP_ROOT, ignore_errors=True)


def _truncate_all() -> None:
    from sqlalchemy import text

    from app.db.session import engine

    table_order = [
        "follow_through_tasks", "outcome_labels", "observed_events",
        "operator_control_audits", "public_actions", "review_decisions", "action_proposals", "evidence_bundles",
        "policy_versions", "repo_playbook_versions",
        "log_events", "pr_traction", "pull_requests", "validation_results",
        "patches", "issue_engagement_replies", "issue_engagement_snapshots", "issue_comments", "issue_investigations",
        "fix_plans", "no_brainer_opportunities",
        "issues", "pipeline_runs", "repository_pr_patterns", "repository_scan",
        "repository_understanding", "repository_profile", "repository_health_signals", "contribution_rules",
        "repo_strategy", "discovered_repositories", "settings_kv",
        "repositories", "users",
    ]
    with engine.begin() as conn:
        for t in table_order:
            try:
                conn.execute(text(f"DELETE FROM {t}"))
            except Exception:
                pass


@pytest.fixture()
def tmp_env(tmp_path) -> Iterator[Path]:
    """Per-test isolation: clean tables, point WORKDIR at a fresh tmp."""
    os.environ["WORKDIR"] = str(tmp_path / "workspace")
    # patch the singleton settings.workdir live (avoid reload)
    from app.config import settings as cfg
    cfg.workdir = tmp_path / "workspace"

    _truncate_all()
    from app.seed import ensure_seed_user
    ensure_seed_user()

    yield tmp_path

    _truncate_all()


@pytest.fixture()
def db(tmp_env):
    from app.db.session import session_scope
    s = session_scope()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def client(tmp_env):
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)
