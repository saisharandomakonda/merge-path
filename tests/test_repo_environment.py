"""Validation needs the target project's toolchain, not the host's."""

from __future__ import annotations

import os
from pathlib import Path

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


def test_command_resolves_against_supplied_env_path(tmp_path):
    """A tool present only in the supplied PATH must still be found.

    subprocess resolves argv[0] via the parent PATH, so without explicit
    resolution a venv-only tool fails with exit 127 even though it exists.
    """
    import stat

    from app.sandbox import runner

    bindir = tmp_path / "tools"
    bindir.mkdir()
    tool = bindir / "onlyhere"
    tool.write_text("#!/bin/sh\necho found-it\n")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)

    env = {"PATH": str(bindir)}
    result = runner.run("onlyhere", cwd=tmp_path, timeout=30, env=env)
    assert result.exit_code == 0
    assert "found-it" in result.stdout


def test_python_env_makes_pytest_runnable(tmp_path):
    """End to end: provision, then actually execute pytest from the venv."""
    from app.sandbox import runner
    from app.services.repo_environment import ensure_environment, environment_for

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "s"\nversion = "0.1.0"\n')
    assert ensure_environment(tmp_path, stack="python", install_commands=[])["ready"]
    result = runner.run(
        "pytest --version", cwd=tmp_path, timeout=120, env=environment_for(tmp_path)
    )
    assert result.exit_code == 0, result.stderr


def test_validator_prefers_profile_language_over_disk_detection(tmp_path):
    """The on-disk detector mislabels Python repos that ship package.json."""
    from types import SimpleNamespace

    from app.services.validator import _stack_for

    (tmp_path / "package.json").write_text("{}")
    profile = SimpleNamespace(primary_language="python")
    assert _stack_for(profile, tmp_path) == "python"


def test_validator_falls_back_to_disk_detection(tmp_path):
    from types import SimpleNamespace

    from app.services.validator import _stack_for

    (tmp_path / "package.json").write_text("{}")
    assert _stack_for(SimpleNamespace(primary_language=None), tmp_path) == "javascript"
    assert _stack_for(None, tmp_path) == "javascript"


def test_marker_from_a_different_stack_does_not_short_circuit(tmp_path):
    """An environment built for the wrong stack must be rebuilt, not reused."""
    from app.services.repo_environment import _MARKER, ensure_environment

    (tmp_path / _MARKER).write_text("javascript\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname="s"\nversion="0.1.0"\n')
    result = ensure_environment(tmp_path, stack="python", install_commands=[])
    assert result["skipped"] is False
    assert result["ready"] is True
    assert (tmp_path / _MARKER).read_text().strip() == "python"


def test_child_commands_keep_their_scratch_inside_the_checkout(tmp_path):
    """Abandoned wheel unpacks in the shared /tmp filled the disk (30 GB)."""
    from app.services.repo_environment import environment_for

    env = environment_for(tmp_path)
    scratch = env["TMPDIR"]
    assert scratch.startswith(str(tmp_path)), scratch
    assert Path(scratch).is_dir()
    assert env["PIP_NO_CACHE_DIR"] == "1"
