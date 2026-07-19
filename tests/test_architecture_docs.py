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
