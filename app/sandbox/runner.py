"""Subprocess runner with timeout — used for tests, lint, install, etc."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommandResult:
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False


def _resolve_argv(command: str, env: dict[str, str] | None) -> list[str]:
    """Split a command, resolving the program against ``env``'s PATH.

    ``subprocess`` looks the executable up in the *parent* process PATH even
    when a different ``env`` is supplied, so a tool installed only in the
    per-repo virtualenv would still fail with "No such file or directory".
    Resolving argv[0] ourselves is what makes the provisioned toolchain usable.
    """
    argv = shlex.split(command, posix=True)
    if not argv or env is None:
        return argv
    resolved = shutil.which(argv[0], path=env.get("PATH"))
    if resolved:
        argv[0] = resolved
    return argv


def run(
    command: str,
    *,
    cwd: str | Path,
    timeout: int = 600,
    env: dict[str, str] | None = None,
) -> CommandResult:
    """Run one command. ``env`` replaces the child environment when supplied."""
    start = time.time()
    argv = _resolve_argv(command, env)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            command=command,
            exit_code=124,
            stdout=(exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            stderr=(exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""),
            duration_seconds=time.time() - start,
            timed_out=True,
        )
    except FileNotFoundError as exc:
        return CommandResult(
            command=command,
            exit_code=127,
            stdout="",
            stderr=str(exc),
            duration_seconds=time.time() - start,
        )
    return CommandResult(
        command=command,
        exit_code=proc.returncode,
        stdout=(proc.stdout or "")[:50_000],
        stderr=(proc.stderr or "")[:50_000],
        duration_seconds=time.time() - start,
    )
