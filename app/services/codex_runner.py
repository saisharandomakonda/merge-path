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
import tempfile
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


def _safe_diff(cwd: str) -> str:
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


class CodexRunner:
    def __init__(self, *, binary: str | None = None, default_timeout: int | None = None) -> None:
        self.binary = binary or settings.codex_binary
        self.default_timeout = default_timeout or settings.codex_default_timeout

    def health_check(self) -> bool:
        if shutil.which(self.binary) is None:
            return False
        try:
            proc = subprocess.run(
                [self.binary, "--version"], capture_output=True, text=True, timeout=5
            )
            return proc.returncode == 0
        except Exception:
            return False

    def invoke(self, inv: CodexInvocation) -> CodexResult:
        return self._invoke_real(inv)

    def _invoke_real(self, inv: CodexInvocation) -> CodexResult:
        if shutil.which(self.binary) is None:
            return CodexResult(
                success=False,
                error="codex_not_installed",
                exit_code=127,
                raw_stderr=f"{self.binary} not found on PATH",
            )

        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(inv.prompt)
            prompt_path = f.name

        cmd = [
            self.binary,
            "exec",
            "--cwd",
            inv.cwd,
            "--prompt-file",
            prompt_path,
            "--non-interactive",
        ]
        for fp in inv.files_in_scope:
            cmd.extend(["--scope", fp])
        if inv.max_loc:
            cmd.extend(["--max-loc", str(inv.max_loc)])

        # Build a clean env that always carries the API keys + PATH for the
        # subprocess. We start from os.environ (so PATH, HOME, etc. survive)
        # and then explicitly set the OpenAI/Codex keys from settings. This
        # way the user only needs to populate `.env`; nothing has to be
        # exported in their shell.
        env = {**os.environ, "CODEX_NONINTERACTIVE": "1"}
        if settings.openai_api_key:
            env["OPENAI_API_KEY"] = settings.openai_api_key
        codex_key = settings.effective_codex_api_key
        if codex_key:
            env["CODEX_API_KEY"] = codex_key
        start = time.time()
        try:
            proc = subprocess.run(
                cmd,
                cwd=inv.cwd,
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
        finally:
            try:
                os.unlink(prompt_path)
            except Exception:
                pass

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
