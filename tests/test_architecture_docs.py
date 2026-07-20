import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_canonical_architecture_files_exist() -> None:
    required = (
        "build_docs/prd/PRD.md",
        "build_docs/specs/01_architecture.md",
        "build_docs/data/DATA_MODEL.md",
        "build_docs/api/API_CONTRACT.md",
        "build_docs/specs/08_self_improving_contribution_architecture.md",
        "build_docs/checklists/self_improving_delivery_plan.md",
    )

    missing = [path for path in required if not (ROOT / path).is_file()]

    assert not missing, f"missing canonical architecture files: {missing}"


def test_agent_runtime_contract_matches_the_implemented_stack() -> None:
    for relative_path in ("AGENTS.md", "CLAUDE.md", "build_docs/README.md"):
        text = _read(relative_path)
        assert "ARQ" in text, relative_path
        assert "SQLite" in text, relative_path
        assert "Celery + Redis" not in text, relative_path
        assert "PostgreSQL 15+" not in text, relative_path


def test_self_improving_architecture_keeps_learning_bounded() -> None:
    text = _read("build_docs/specs/08_self_improving_contribution_architecture.md").lower()
    required_contracts = (
        "silence is the default",
        "public action gateway",
        "immutable evidence bundle",
        "independent self-review",
        "historical replay",
        "shadow mode",
        "human approval",
        "automatic rollback",
        "cannot activate policy",
        "no github write capability",
    )

    missing = [contract for contract in required_contracts if contract not in text]

    assert not missing, f"missing self-improvement guardrails: {missing}"


def test_delivery_plan_covers_all_release_stages() -> None:
    text = _read("build_docs/checklists/self_improving_delivery_plan.md")
    for milestone in range(8):
        assert f"M{milestone}" in text

    for gate in ("Historical replay", "Shadow", "canary", "rollback"):
        assert gate.lower() in text.lower()


def test_canonical_operational_docs_do_not_reintroduce_retired_runtime() -> None:
    operational_docs = (
        "build_docs/api/API_CONTRACT.md",
        "build_docs/checklists/acceptance_criteria.md",
        "build_docs/checklists/done_checklist.md",
        "build_docs/policies/failure_modes.md",
    )
    retired_claims = (
        "Celery",
        "Postgres",
        "receive a valid JWT",
        "Authorization: Bearer <jwt>",
        "mandatory first-contact",
    )

    for relative_path in operational_docs:
        text = _read(relative_path)
        found = [claim for claim in retired_claims if claim in text]
        assert not found, f"retired runtime claims in {relative_path}: {found}"


def test_local_external_write_defaults_are_fail_closed() -> None:
    config = _read("app/config.py")
    env_example = _read(".env.example")

    assert "github_writes_enabled: bool = False" in config
    assert "auto_engage_after_onboarding: bool = False" in config
    assert "discussion_engager_enabled: bool = False" in config
    assert "GITHUB_WRITES_ENABLED=false" in env_example
    assert "AUTO_ENGAGE_AFTER_ONBOARDING=false" in env_example
    assert "DISCUSSION_ENGAGER_ENABLED=false" in env_example


def test_m0_prompt_manifest_is_preserved_as_historical_baseline() -> None:
    manifest = json.loads(_read("build_docs/baselines/m0_prompt_manifest.json"))
    assert manifest["algorithm"] == "sha256"
    assert manifest["baseline_base_commit"]
    assert manifest["files"]

    for entry in manifest["files"]:
        assert (ROOT / entry["path"]).is_file(), entry["path"]
        assert len(entry["sha256"]) == 64
        int(entry["sha256"], 16)


def test_m0_runtime_snapshot_is_read_only_and_secret_free() -> None:
    snapshot = json.loads(_read("build_docs/baselines/m0_runtime_snapshot.json"))

    assert snapshot["capture_mode"] == "read_only"
    assert snapshot["live_state_mutated"] is False
    assert snapshot["secrets_included"] is False
    assert snapshot["local"]["github_writes_enabled_default"] is False
    assert snapshot["deployed"]["commit"]
    assert snapshot["deployed"]["outcome_baseline"]["pull_requests_total"] == 0


def test_m2_has_no_remote_git_push_caller() -> None:
    callers: list[str] = []
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if '"push", "-u", "origin"' in text or "'push', '-u', 'origin'" in text:
            callers.append(path.relative_to(ROOT).as_posix())

    assert callers == []
