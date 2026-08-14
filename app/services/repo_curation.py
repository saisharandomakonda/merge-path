"""Which ten repositories, and for how long.

Volume mode treated repositories as interchangeable supply: 84 of them open at
once, each visited whenever it happened to hold an eligible issue. That is a
good way to touch a lot of projects and a poor way to become known in any of
them. Nobody at repository 61 recognises us; a maintainer who replied last
Tuesday is never followed up with, because by Tuesday the pool had rotated.

Paced mode makes the opposite trade. One cohort — ``paced_cohort_size``
repositories — held for ``paced_cohort_tenure_days``, chosen for the one
property that decides whether contributions go anywhere: **do the maintainers
actually engage?** A repository with two thousand open issues and a silent
maintainer converts nothing. One with forty open issues, a median first
response inside a day, and a track record of merging outside pull requests
converts almost everything.

Selection reads the health signals the scanner already collects, so choosing a
cohort costs no extra GitHub quota. The cohort is stored as a setting rather
than a column: it is a scheduling decision with a one-week life, not a fact
about the repository.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Repository, RepositoryHealthSignal, SettingKV, User
from app.utils.logging import get_logger

_log = get_logger(__name__)

COHORT_KEY = "paced:cohort"
NOT_IN_COHORT_REASON = "not_in_cohort"

# A hand-checked cohort, selected 2026-08-14 from live signals and recorded in
# docs/northstar/cohort_v1.json with a reason per repository. It exists because
# the automatic scorer cannot be trusted yet: `maintainer_response_rate` reads
# 0.0 and `external_merge_rate` reads 1.0 on all 84 repositories, so 60% of the
# score is a constant and every candidate ties. Selection instead used review
# latency, commit recency, eligible-issue supply, and inbound engagement per
# comment we had already sent — the fields that actually vary.
#
# Delete the pin once those two signals are real again; ``select_cohort`` falls
# back to scoring automatically.
PINNED_COHORT_FILE = "docs/northstar/cohort_v1.json"

# Weights sum to 1.0. Responsiveness dominates deliberately: every other
# property is worthless if nobody answers.
_WEIGHTS = {
    "response_rate": 0.35,
    "review_speed": 0.25,
    "external_merge_rate": 0.25,
    "liveness": 0.15,
}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _review_speed_score(median_review_hours: float | None) -> float:
    """Faster median review scores higher; unknown scores neutral-low.

    Full marks inside a day, nothing past a fortnight — beyond that a pull
    request is not being reviewed, it is being stored.
    """
    if median_review_hours is None:
        return 0.3
    hours = float(median_review_hours)
    if hours <= 24:
        return 1.0
    if hours >= 336:  # two weeks
        return 0.0
    return max(0.0, 1.0 - (hours - 24) / (336 - 24))


def _liveness_score(last_commit_at: datetime | None, *, now: datetime) -> float:
    """Recent commits mean somebody is still home."""
    stamp = _aware(last_commit_at)
    if stamp is None:
        return 0.3
    days = (now - stamp).days
    if days <= 7:
        return 1.0
    if days >= 180:
        return 0.0
    return max(0.0, 1.0 - (days - 7) / (180 - 7))


def _latest_signal(db: Session, repo_id: int) -> RepositoryHealthSignal | None:
    return (
        db.query(RepositoryHealthSignal)
        .filter(RepositoryHealthSignal.repo_id == repo_id)
        .order_by(RepositoryHealthSignal.fetched_at.desc())
        .first()
    )


def score_repo(db: Session, repo: Repository, *, now: datetime | None = None) -> float:
    """0.0–1.0: how likely is work here to reach a human who responds?"""
    now = now or datetime.now(UTC)
    signal = _latest_signal(db, repo.id)
    if signal is None:
        # Never scanned. Scoreable only once the scanner has seen it; a zero
        # would be a claim we have not earned, so it sits mid-pack and waits.
        return 0.35
    response_rate = float(signal.maintainer_response_rate or 0.0)
    external_merge = float(signal.external_merge_rate or 0.0)
    return (
        _WEIGHTS["response_rate"] * response_rate
        + _WEIGHTS["review_speed"] * _review_speed_score(signal.median_review_hours)
        + _WEIGHTS["external_merge_rate"] * external_merge
        + _WEIGHTS["liveness"] * _liveness_score(signal.last_commit_at, now=now)
    )


def _pinned_full_names() -> list[str]:
    """The pinned ``owner/name`` list, or empty when the pin is absent.

    A missing or malformed file is not an error: it simply means selection
    falls back to scoring, which is where this ends up once the responsiveness
    signals are trustworthy again.
    """
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / PINNED_COHORT_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    repos = payload.get("repos")
    if not isinstance(repos, list):
        return []
    return [str(entry["repo"]) for entry in repos if isinstance(entry, dict) and entry.get("repo")]


def _read_cohort(db: Session) -> dict[str, Any] | None:
    row = db.query(SettingKV).filter(SettingKV.key == COHORT_KEY).first()
    value = row.value if row else None
    return value if isinstance(value, dict) else None


def cohort_repo_ids(db: Session) -> list[int]:
    """The repository ids in the current cohort, empty if none is held."""
    cohort = _read_cohort(db)
    if not cohort:
        return []
    return [int(x) for x in cohort.get("repo_ids", [])]


def cohort_is_current(db: Session, *, now: datetime | None = None) -> bool:
    """True while the held cohort is still inside its tenure."""
    cohort = _read_cohort(db)
    if not cohort or not cohort.get("repo_ids"):
        return False
    chosen = cohort.get("chosen_at")
    if not chosen:
        return False
    try:
        stamp = _aware(datetime.fromisoformat(str(chosen)))
    except ValueError:
        return False
    if stamp is None:
        return False
    now = now or datetime.now(UTC)
    return stamp >= now - timedelta(days=settings.paced_cohort_tenure_days)


def select_cohort(
    db: Session, user: User, *, now: datetime | None = None, force: bool = False
) -> dict[str, Any]:
    """Choose (or keep) the cohort, and pause everything outside it.

    Re-selection only happens when the tenure has run out. Swapping the cohort
    mid-week would abandon exactly the conversations it exists to sustain.
    """
    now = now or datetime.now(UTC)
    if not settings.paced_mode:
        return {"selected": [], "skipped": "paced_mode_off"}
    if not force and cohort_is_current(db, now=now):
        return {"selected": cohort_repo_ids(db), "kept": True}

    # A cohort is a claim about upstream. Never redraw one from scans that
    # could not read anything — the same rule that keeps retirement honest.
    from app.services.github_health import credential_ok

    if not credential_ok(db):
        return {"selected": cohort_repo_ids(db), "skipped": "github_credential_rejected"}

    candidates = db.query(Repository).filter(Repository.user_id == user.id).all()
    if not candidates:
        return {"selected": [], "skipped": "no_repositories"}

    pinned = _pinned_full_names()
    by_name = {f"{repo.upstream_owner}/{repo.upstream_name}": repo for repo in candidates}
    resolved = [by_name[name] for name in pinned if name in by_name] if pinned else []
    if pinned and not resolved:
        # The pin names nothing we actually have. Honouring it would pause every
        # repository and leave the system with no work at all, so the scorer —
        # imperfect as it is — is the safer answer.
        _log.warning("pinned cohort matched no repository in the pool; scoring instead")
    if resolved:
        chosen = resolved
        ranked = [(1.0, repo) for repo in chosen]
        missing = [name for name in pinned if name not in by_name]
        if missing:
            _log.warning("pinned cohort names not in the pool: %s", ", ".join(missing))
    else:
        ranked = sorted(
            ((score_repo(db, repo, now=now), repo) for repo in candidates),
            key=lambda pair: (-pair[0], pair[1].id),
        )
        chosen = [repo for _score, repo in ranked[: settings.paced_cohort_size]]
    chosen_ids = [repo.id for repo in chosen]

    for repo in candidates:
        inside = repo.id in chosen_ids
        if inside and repo.paused and repo.pause_reason == NOT_IN_COHORT_REASON:
            repo.paused = False
            repo.pause_reason = None
        elif not inside and not repo.paused:
            repo.paused = True
            repo.pause_reason = NOT_IN_COHORT_REASON

    payload = {
        "repo_ids": chosen_ids,
        "chosen_at": now.isoformat(),
        "scores": {str(repo.id): round(score, 4) for score, repo in ranked[: settings.paced_cohort_size]},
    }
    row = db.query(SettingKV).filter(SettingKV.key == COHORT_KEY).first()
    if row is None:
        db.add(SettingKV(key=COHORT_KEY, value=payload))
    else:
        row.value = payload
    db.flush()
    _log.info("paced cohort selected: %d repositories for %d days", len(chosen_ids), settings.paced_cohort_tenure_days)
    return {"selected": chosen_ids, "kept": False}


def cohort_summary(db: Session) -> dict[str, Any]:
    """What the dashboard and the doctor need to show about the cohort."""
    cohort = _read_cohort(db) or {}
    repo_ids = [int(x) for x in cohort.get("repo_ids", [])]
    names = dict(
        db.query(Repository.id, func.concat(Repository.upstream_owner, "/", Repository.upstream_name))
        .filter(Repository.id.in_(repo_ids))
        .all()
    ) if repo_ids else {}
    return {
        "size": len(repo_ids),
        "target_size": settings.paced_cohort_size,
        "chosen_at": cohort.get("chosen_at"),
        "current": cohort_is_current(db),
        "repos": [names.get(rid, str(rid)) for rid in repo_ids],
    }
