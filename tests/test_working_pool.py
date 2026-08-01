"""Working pool rotation: exhausted repos rest, fresh ones take their slot."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.config import settings
from app.db.models import Issue, PipelineRun, PullRequest, Repository, User
from app.services.working_pool import (
    EXHAUSTED_REASON,
    retire_exhausted_repos,
    revive_rested_repos,
)


def _repo(db, name: str) -> Repository:
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/o/{name}",
        upstream_owner="o",
        upstream_name=name,
        fork_url=f"https://github.com/me/{name}",
        fork_owner="me",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    return repo


def _fresh_index(db, repo: Repository, *, minutes_ago: int = 5) -> None:
    moment = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    db.add(
        PipelineRun(
            repo_id=repo.id,
            kind="rescan",
            status="succeeded",
            created_at=moment,
            finished_at=moment,
        )
    )
    db.flush()


def test_repo_without_candidates_is_retired_and_rests(db, tmp_env):
    repo = _repo(db, "dry")
    _fresh_index(db, repo)

    retired = retire_exhausted_repos(db)

    assert repo.id in retired
    assert repo.paused is True
    assert repo.pause_reason == EXHAUSTED_REASON
    assert repo.cooldown_until is not None


def test_repo_with_an_eligible_issue_keeps_its_slot(db, tmp_env):
    repo = _repo(db, "busy")
    _fresh_index(db, repo)
    db.add(
        Issue(
            repo_id=repo.id,
            github_number=1,
            title="real bug",
            github_state="open",
            status="detected",
            eligibility_verdict="eligible",
        )
    )
    db.flush()

    assert retire_exhausted_repos(db) == []
    assert repo.paused is False


def test_stale_index_is_never_read_as_exhaustion(db, tmp_env):
    """An empty result only counts when we looked recently."""
    repo = _repo(db, "unscanned")
    _fresh_index(db, repo, minutes_ago=settings.pool_index_freshness_minutes + 60)

    assert retire_exhausted_repos(db) == []
    assert repo.paused is False


def test_repo_with_our_open_pr_is_never_retired(db, tmp_env):
    """We do not walk away while a maintainer may still reply."""
    repo = _repo(db, "awaiting-review")
    _fresh_index(db, repo)
    db.add(
        PullRequest(
            repo_id=repo.id,
            upstream_pr_number=7,
            opened_at=datetime.now(UTC),
            title="fix",
        )
    )
    db.flush()

    assert retire_exhausted_repos(db) == []
    assert repo.paused is False


def test_rested_repo_comes_back_after_cooldown_and_is_reindexed(db, tmp_env):
    repo = _repo(db, "rested")
    repo.paused = True
    repo.pause_reason = EXHAUSTED_REASON
    repo.cooldown_until = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()

    revived = revive_rested_repos(db)

    assert repo.id in revived
    assert repo.paused is False
    assert repo.pause_reason is None
    queued = (
        db.query(PipelineRun)
        .filter(PipelineRun.repo_id == repo.id, PipelineRun.kind == "rescan")
        .count()
    )
    assert queued == 1


def test_repo_still_cooling_down_stays_rested(db, tmp_env):
    repo = _repo(db, "cooling")
    repo.paused = True
    repo.pause_reason = EXHAUSTED_REASON
    repo.cooldown_until = datetime.now(UTC) + timedelta(hours=4)
    db.flush()

    assert revive_rested_repos(db) == []
    assert repo.paused is True


def test_manually_paused_repo_is_never_auto_revived(db, tmp_env):
    """Only exhaustion rests a repo; an operator pause is left alone."""
    repo = _repo(db, "operator-paused")
    repo.paused = True
    repo.pause_reason = "reputation risk"
    repo.cooldown_until = datetime.now(UTC) - timedelta(days=1)
    db.flush()

    assert revive_rested_repos(db) == []
    assert repo.paused is True


def test_janitor_leaves_disk_alone_when_there_is_room(db, tmp_env, monkeypatch):
    from collections import namedtuple

    from app.config import settings
    from app.services import working_pool

    settings.repos_dir.mkdir(parents=True, exist_ok=True)
    (settings.repos_dir / "999").mkdir(exist_ok=True)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(working_pool.shutil, "disk_usage", lambda _p: Usage(100, 10, 90))

    result = working_pool.prune_workspace(db)

    assert result["pruned"] == []
    assert (settings.repos_dir / "999").exists()


def test_janitor_drops_cold_clones_but_never_a_working_repo(db, tmp_env, monkeypatch):
    """Deleting a checkout mid-run kills the job — that must never happen."""
    from collections import namedtuple

    from app.config import settings
    from app.db.models import PipelineRun
    from app.services import working_pool

    busy = _repo(db, "busy-clone")
    cold = _repo(db, "cold-clone")
    db.add(PipelineRun(repo_id=busy.id, kind="contribution", status="running"))
    db.flush()

    settings.repos_dir.mkdir(parents=True, exist_ok=True)
    for repo in (busy, cold):
        (settings.repos_dir / str(repo.id)).mkdir(exist_ok=True)

    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(working_pool.shutil, "disk_usage", lambda _p: Usage(100, 95, 5))

    result = working_pool.prune_workspace(db)

    assert str(cold.id) in result["pruned"]
    assert str(busy.id) not in result["pruned"]
    assert (settings.repos_dir / str(busy.id)).exists()
    assert not (settings.repos_dir / str(cold.id)).exists()
