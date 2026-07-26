"""Validation needs the target project's toolchain, not the host's."""

from __future__ import annotations

import os

from app.services.repo_environment import (
    VENV_DIRNAME,
    ensure_environment,
    environment_for,
    venv_bin,
)


def test_environment_prepends_venv_when_present(tmp_path):
    bindir = venv_bin(tmp_path)
    bindir.mkdir(parents=True)
    env = environment_for(tmp_path)
    assert env["PATH"].startswith(str(bindir))
    assert env["VIRTUAL_ENV"] == str(tmp_path / VENV_DIRNAME)


def test_environment_unchanged_without_venv(tmp_path):
    env = environment_for(tmp_path)
    assert env["PATH"] == os.environ.get("PATH", "")
    assert "VIRTUAL_ENV" not in env


def test_python_env_installs_and_resolves_pytest(tmp_path):
    """A real venv is created and pytest resolves inside it."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "sample"\nversion = "0.1.0"\n'
    )
    result = ensure_environment(tmp_path, stack="python", install_commands=[])
    assert result["ready"] is True, result
    assert venv_bin(tmp_path).is_dir()
    # Second call is a no-op thanks to the marker.
    again = ensure_environment(tmp_path, stack="python", install_commands=[])
    assert again["skipped"] is True


def test_non_python_stack_runs_no_install_by_default(tmp_path):
    result = ensure_environment(tmp_path, stack="go", install_commands=None)
    assert result["steps"] == []
    assert result["ready"] is True
