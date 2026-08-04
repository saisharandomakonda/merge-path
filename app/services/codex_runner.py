"""Codex CLI wrapper.

Per `DECISIONS.md`: prefer the official Python SDK (``openai-codex-sdk``);
fall back to subprocess.

The SDK package isn't on PyPI for many environments, so we keep the
subprocess path as the working default and treat the SDK as best-effort.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.config import settings
from app.utils.logging import get_logger

_log = get_logger(__name__)


@dataclass
class CodexInvocation:
    cwd: str
    prompt: str
    files_in_scope: list[str] = field(default_factory=list)
    max_loc: int = 200
    timeout_seconds: int = 600
    output_target: str | None = None  # e.g. "fix_plan.json", "comment.md", "pr.json"
    capture_last_message: bool = False


@dataclass
class CodexResult:
    success: bool
    diff: str | None = None
    files_modified: list[str] = field(default_factory=list)
    files_added: list[str] = field(default_factory=list)
    files_deleted: list[str] = field(default_factory=list)
    raw_stdout: str = ""
    raw_stderr: str = ""
    exit_code: int = 0
    duration_seconds: float = 0.0
    error: str | None = None
    output_text: str | None = None  # contents of output_target if any


def _git(cwd: str, *args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    return proc.returncode, proc.stdout, proc.stderr


# Failures only the owner can clear. Both used to surface as `empty_diff`,
# which reads as "the model chose not to change anything" — the opposite of
# the truth, and the reason a whole day passed with no pull requests before
# anyone looked at the credential.
_CREDENTIAL_FAILURES = {
    "codex_no_credits": (
        "no credits remaining",
        "insufficient_quota",
        "exceeded your current quota",
        "billing",
    ),
    "codex_auth_failed": (
        "401 unauthorized",
        "missing bearer",
        "invalid api key",
        "incorrect api key",
        "not logged in",
        "please run `codex login`",
    ),
}


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def has_stored_login() -> bool:
    """True when `codex login` has left a usable session on this machine."""
    try:
        return (codex_home() / "auth.json").is_file()
    except OSError:
        return False


def _credential_failure(stderr: str | None) -> str | None:
    """Return the specific owner-actionable failure code, if that's what this is."""
    text = (stderr or "").lower()
    for code, markers in _CREDENTIAL_FAILURES.items():
        if any(marker in text for marker in markers):
            return code
    return None


def _safe_diff(cwd: str) -> str:
    # Include new files in the diff without staging their contents. This lets
    # downstream guardrails see tests/files Codex created from scratch.
    _git(cwd, "add", "-N", ".")
    rc, out, _ = _git(cwd, "diff", "HEAD")
    return out if rc == 0 else ""


def _parse_diff_files(diff: str) -> tuple[list[str], list[str], list[str]]:
    modified: list[str] = []
    added: list[str] = []
    deleted: list[str] = []
    cur_status = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            cur_status = "modified"
        elif line.startswith("new file"):
            cur_status = "added"
        elif line.startswith("deleted file"):
            cur_status = "deleted"
        elif line.startswith("+++ b/") and cur_status:
            path = line[6:]
            if path == "/dev/null":
                continue
            if cur_status == "added":
                added.append(path)
            elif cur_status == "deleted":
                deleted.append(path)
            else:
                modified.append(path)
            cur_status = None
    return modified, added, deleted


def _prompt_with_runner_constraints(inv: CodexInvocation) -> str:
    constraints = [
        "## Mergepath runner constraints",
        "You are running through `codex exec` in non-interactive automation.",
    ]
    if inv.capture_last_message and inv.output_target:
        constraints.append(
            f"Return the requested output as your final response. The CLI will save it to `{inv.output_target}`."
        )
        constraints.append("Do not edit files.")
    elif inv.output_target:
        constraints.append(f"Write the requested structured output to `{inv.output_target}`.")
    if inv.capture_last_message:
        pass
    elif inv.files_in_scope:
        allowed = "\n".join(f"- `{path}`" for path in inv.files_in_scope)
        constraints.append(f"Modify only these files unless a test file is explicitly required:\n{allowed}")
    elif inv.output_target:
        constraints.append(f"Do not modify source files; only write `{inv.output_target}`.")
    if inv.max_loc:
        constraints.append(f"Keep the diff under {inv.max_loc} added+removed lines.")
    constraints.append("Do not ask for approval. Finish by saving files and ending the turn.")
    return f"{inv.prompt.rstrip()}\n\n" + "\n".join(constraints) + "\n"


class CodexRunner:
    def __init__(self, *, binary: str | None = None, default_timeout: int | None = None) -> None:
        self.binary = binary or settings.codex_binary
        self.default_timeout = default_timeout or settings.codex_default_timeout

    def health_check(self) -> bool:
        binary = shutil.which(self.binary)
        if binary is None:
            return False
        try:
            proc = subprocess.run(
                [binary, "--version"], capture_output=True, text=True, timeout=5
            )
            return proc.returncode == 0
        except Exception:
            return False

    def invoke(self, inv: CodexInvocation) -> CodexResult:
        return self._invoke_real(inv)

    def _invoke_real(self, inv: CodexInvocation) -> CodexResult:
        binary = shutil.which(self.binary)
        if binary is None:
            return CodexResult(
                success=False,
                error="codex_not_installed",
                exit_code=127,
                raw_stderr=f"{self.binary} not found on PATH",
            )

        cmd = [
            binary,
            "-a",
            "never",
            "-s",
            "workspace-write",
            "exec",
            "--cd",
            inv.cwd,
            "--color",
            "never",
            "--ephemeral",
        ]
        if inv.capture_last_message and inv.output_target:
            cmd.extend(["--output-last-message", inv.output_target])

        # Start from os.environ so PATH, HOME, and CODEX_HOME survive. When no
        # explicit Codex API key is configured, remove API-key env vars for the
        # subprocess so the CLI can use its stored ChatGPT/Codex login instead
        # of accidentally billing the OpenAI API key from `.env`.
        env = {**os.environ, "CODEX_NONINTERACTIVE": "1"}
        if has_stored_login():
            # A `codex login` session means a subscription plan. Injecting an
            # API key here would silently route every run to metered API
            # billing instead — the opposite of what the owner is paying for.
            env.pop("CODEX_API_KEY", None)
            env.pop("OPENAI_API_KEY", None)
        elif settings.codex_api_key:
            # No stored login: fall back to the key. The CLI authenticates with
            # OPENAI_API_KEY; CODEX_API_KEY alone leaves it with no bearer
            # token, so both are set. That gap went unnoticed while a login
            # existed — when auth.json disappeared on 2026-08-04 every run
            # returned 401, was recorded as `empty_diff`, and a full day passed
            # with no pull requests.
            env["CODEX_API_KEY"] = settings.codex_api_key
            env["OPENAI_API_KEY"] = settings.codex_api_key
        else:
            env.pop("CODEX_API_KEY", None)
            env.pop("OPENAI_API_KEY", None)
        start = time.time()
        try:
            proc = subprocess.run(
                cmd,
                cwd=inv.cwd,
                input=_prompt_with_runner_constraints(inv),
                capture_output=True,
                text=True,
                timeout=inv.timeout_seconds or self.default_timeout,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return CodexResult(
                success=False,
                error="codex_timeout",
                exit_code=124,
                duration_seconds=time.time() - start,
            )
        except Exception as exc:  # pragma: no cover
            return CodexResult(success=False, error=f"codex_exception:{exc}", exit_code=1)

        credential_failure = (
            _credential_failure(proc.stderr) if proc.returncode != 0 else None
        )
        if credential_failure:
            return CodexResult(
                success=False,
                error=credential_failure,
                exit_code=proc.returncode,
                raw_stderr=proc.stderr[-4000:],
                duration_seconds=time.time() - start,
            )

        diff = _safe_diff(inv.cwd)
        modified, added, deleted = _parse_diff_files(diff)
        output_text = None
        if inv.output_target:
            p = Path(inv.cwd) / inv.output_target
            if p.exists():
                try:
                    output_text = p.read_text(errors="replace")
                except Exception:
                    output_text = None

        return CodexResult(
            success=(proc.returncode == 0),
            diff=diff or None,
            files_modified=modified,
            files_added=added,
            files_deleted=deleted,
            raw_stdout=proc.stdout[:8000],
            raw_stderr=proc.stderr[:8000],
            exit_code=proc.returncode,
            duration_seconds=time.time() - start,
            output_text=output_text,
            error=None if proc.returncode == 0 else f"codex_exit_{proc.returncode}",
        )
