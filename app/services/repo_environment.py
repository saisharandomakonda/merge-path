"""Provision a target repository's toolchain so validation can actually run.

The validator invoked ``pytest -x`` directly and got exit 127 — the tool was
never installed, so every generated patch failed validation and no
contribution could ever be proposed.  A patch that cannot be validated must
not be shipped, so the fix is to give the checkout a real environment rather
than to relax the gate.

For Python we build a per-repo virtualenv and run the profile's install
commands inside it; the venv's ``bin`` is then prepended to ``PATH`` for every
validation command.  Other stacks reuse the ambient toolchain (``go``,
``cargo`` and ``npm`` resolve their own dependencies), so we only run their
install step.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any

from app.sandbox import runner
from app.utils.logging import get_logger

_log = get_logger(__name__)

VENV_DIRNAME = ".mergepath-venv"
INSTALL_TIMEOUT_SECONDS = 900
_MARKER = ".mergepath-install-ok"
_INSTALL_TMP = ".mergepath-install-tmp"


def venv_bin(root: Path) -> Path:
    """Path to the per-repo virtualenv's executable directory."""
    venv = root / VENV_DIRNAME
    return venv / ("Scripts" if os.name == "nt" else "bin")


def environment_for(root: Path) -> dict[str, str]:
    """Child environment for validation commands in this checkout.

    Prepends the repo venv when one exists so ``pytest``/``ruff`` resolve to
    the project's own installed tools rather than failing to resolve at all.
    """
    env = dict(os.environ)
    bindir = venv_bin(root)
    if bindir.is_dir():
        env["PATH"] = f"{bindir}{os.pathsep}{env.get('PATH', '')}"
        env["VIRTUAL_ENV"] = str(root / VENV_DIRNAME)
        env.pop("PYTHONHOME", None)
    # Every child command in a checkout gets its scratch inside that checkout.
    # Installers unpack multi-gigabyte wheels into TMPDIR and abandon the
    # directory when a timeout kills them; pointed at the shared /tmp that
    # debris reached 30 GB and filled the disk, after which SQLite failed every
    # write. Contained here it dies with the clone the janitor already prunes.
    scratch = root / _INSTALL_TMP
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(scratch)
    except OSError:
        pass
    env["PIP_NO_CACHE_DIR"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def _ensure_venv(root: Path) -> tuple[bool, str]:
    if venv_bin(root).is_dir():
        return True, "venv already present"
    result = runner.run(
        f"{sys.executable} -m venv {VENV_DIRNAME}", cwd=root, timeout=300
    )
    if result.exit_code != 0:
        return False, f"venv creation failed: {result.stderr[:200]}"
    return True, "venv created"


def ensure_environment(
    root: Path,
    *,
    stack: str,
    install_commands: list[str] | None,
    force: bool = False,
) -> dict[str, Any]:
    """Install the checkout's dependencies once, and report what happened.

    Idempotent: a marker file records success so repeated pipeline runs do not
    reinstall. Returns a structured result; callers should treat ``ready`` as
    "validation commands can now resolve their tools".
    """
    marker = root / _MARKER
    if marker.exists() and not force:
        # The marker records which stack it was provisioned for: a later,
        # corrected stack detection must not be short-circuited by an
        # environment built for the wrong ecosystem.
        previous = marker.read_text(encoding="utf-8").strip()
        if previous == stack:
            return {"ready": True, "skipped": True, "reason": "already_installed", "steps": []}

    steps: list[dict[str, Any]] = []
    env = dict(os.environ)

    if stack == "python":
        ok, detail = _ensure_venv(root)
        steps.append({"step": "venv", "ok": ok, "detail": detail})
        if not ok:
            return {"ready": False, "skipped": False, "reason": "venv_failed", "steps": steps}
        env = environment_for(root)
        # A project may declare no install command; make sure the test runner
        # itself exists so validation is not blocked by a missing tool.
        commands = list(install_commands or ["pip install -e ."])
        commands.append("pip install pytest ruff")
    else:
        commands = list(install_commands or [])

    # Installers unpack multi-gigabyte wheels into TMPDIR and, when the install
    # timeout kills them mid-download, leave the unpack directory behind. On
    # 2026-08-01 that leak reached 30 GB of /tmp/pip-unpack-* and filled the
    # disk, after which SQLite failed every write. Pointing TMPDIR inside the
    # checkout keeps the debris with the clone the janitor already prunes, and
    # the cache is disabled so a shared cache cannot grow without bound either.
    scratch = root / _INSTALL_TMP
    scratch.mkdir(parents=True, exist_ok=True)
    env["TMPDIR"] = str(scratch)
    env["PIP_NO_CACHE_DIR"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    try:
        for command in commands:
            result = runner.run(command, cwd=root, timeout=INSTALL_TIMEOUT_SECONDS, env=env)
            steps.append(
                {
                    "step": command,
                    "ok": result.exit_code == 0,
                    "exit_code": result.exit_code,
                    "detail": (result.stderr or result.stdout)[-300:],
                }
            )
            if result.timed_out:
                return {
                    "ready": False,
                    "skipped": False,
                    "reason": "install_timeout",
                    "steps": steps,
                }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    # Success is judged by tool resolution, not by installer exit codes: many
    # projects have one optional install command that fails harmlessly.
    probe = "python -c \"import pytest\"" if stack == "python" else "true"
    verified = runner.run(probe, cwd=root, timeout=120, env=environment_for(root))
    ready = verified.exit_code == 0
    if ready:
        marker.write_text(f"{stack}\n", encoding="utf-8")
    _log.info(
        "repo_environment_prepared",
        extra={"root": str(root), "stack": stack, "ready": ready},
    )
    return {
        "ready": ready,
        "skipped": False,
        "reason": None if ready else "toolchain_unresolved",
        "steps": steps,
    }
