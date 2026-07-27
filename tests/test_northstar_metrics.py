"""G3: every dashboard number is a checkable DB count."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.models import Issue, PipelineRun, PullRequest, Repository, User
from app.services.northstar_metrics import build_northstar_metrics


def _seed(db):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/u/ns", upstream_owner="u", upstream_name="ns",
        fork_url="https://github.com/o/ns", fork_owner="o", fork_name="ns",
    )
    db.add(repo)
    db.flush()
    for n, verdict in ((1, "eligible"), (2, "eligible"), (3, "filtered")):
        db.add(Issue(repo_id=repo.id, github_number=n, title=f"i{n}", github_state="open",
                     github_url=f"https://github.com/u/ns/issues/{n}",
                     eligibility_verdict=verdict,
                     repro_checks={"public_value": "verified_code_diagnosis"} if n == 1 else None))
    db.flush()
    issue = db.query(Issue).filter(Issue.github_number == 1).one()
    db.add(PullRequest(repo_id=repo.id, issue_id=issue.id, status="merged",
                       opened_at=datetime.now(UTC)))
    db.add(PipelineRun(repo_id=repo.id, kind="contribution", status="succeeded"))
    db.flush()


def test_metrics_counts_match_seeded_data(db):
    _seed(db)
    m = build_northstar_metrics(db)
    funnel = {row["stage"]: row["count"] for row in m["funnel"]}
    assert funnel["Issues indexed"] == 3
    assert funnel["Eligible"] == 2
    assert funnel["Evidence verified"] == 1
    assert funnel["PR opened"] == 1
    assert funnel["PR merged"] == 1
    assert m["north_star"]["merge_rate"] == 1.0
    assert m["pool"]["repos_active"] == 1


def test_metrics_endpoint_serves(client):
    resp = client.get("/api/v1/metrics/northstar")
    assert resp.status_code == 200
    body = resp.json()
    assert body["north_star"]["target"] == "1 merged PR per day"
    assert len(body["funnel"]) == 8
