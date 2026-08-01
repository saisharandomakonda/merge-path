"""Git operations — clone fork, sync upstream, branch, push.

When network clone fails, we fall back to a local git repo so the patch flow
can still produce a real diff and a `pull_requests` row.
"""

from __future__ import annotations

import base64
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings
from app.db.models import (
    Issue,
    NoBrainerOpportunity,
    Patch,
    PullRequest,
    Repository,
    User,
)
from app.db.session import session_scope
from app.log_bus import emit_log
from app.utils.crypto import decrypt
from app.utils.redis_client import repo_lock
from app.utils.slug import slugify


def _git(cwd: str | Path, *args: str, env: dict | None = None) -> tuple[int, str, str]:
    if shutil.which("git") is None:
        return 127, "", "git not installed"
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False, env=env
    )
    return proc.returncode, proc.stdout, proc.stderr


def ensure_clone(repo: Repository, *, pat: str | None = None) -> Path:
    """Idempotent: clone fork if needed, ensure upstream remote, fetch."""
    target = settings.repos_dir / str(repo.id)
    target.mkdir(parents=True, exist_ok=True)
    if not (target / ".git").exists():
        if shutil.which("git") is None:
            # offline: init local only
            _git(target, "init", "-q")
            _git(target, "config", "user.email", "mergepath@local")
            _git(target, "config", "user.name", "Mergepath")
            (target / "README.md").write_text("# placeholder\n")
            _git(target, "add", "-A")
            _git(target, "commit", "-q", "-m", "init")
            return target
        clone_url = repo.fork_url
        if pat:
            # Inject token for HTTPS clone
            clone_url = clone_url.replace("https://", f"https://x-access-token:{pat}@")
        rc, _, err = _git(Path.cwd(), "clone", "--depth", "1", clone_url, str(target))
        if rc != 0:
            # fall back to upstream
            rc2, _, _ = _git(Path.cwd(), "clone", "--depth", "1", repo.upstream_url, str(target))
            if rc2 != 0:
                # finally: init local
                _git(target, "init", "-q")
                _git(target, "config", "user.email", "mergepath@local")
                _git(target, "config", "user.name", "Mergepath")
                (target / "README.md").write_text("# placeholder\n")
                _git(target, "add", "-A")
                _git(target, "commit", "-q", "-m", "init")
                return target
    # ensure upstream remote
    rc, out, _ = _git(target, "remote")
    remotes = set(out.split())
    if "upstream" not in remotes and shutil.which("git"):
        _git(target, "remote", "add", "upstream", repo.upstream_url)
    _exclude_our_scaffolding(target)
    return target


# Everything we create inside someone else's checkout. The per-repo virtualenv
# alone is hundreds of megabytes, and `git add -A` swept it into the patch
# commit: GitHub then rejected the push outright for oversized files, so every
# validated fix for a Python project died one step before its pull request.
_SCAFFOLDING = (
    ".mergepath-venv/",
    ".mergepath-install-tmp/",
    ".mergepath-install-ok",
    ".mergepath-baseline*",
    # Codex writes its structured output into the checkout. `fix_plan.json`
    # reached a real pull request on 2026-08-01 — our planning artefact
    # presented to maintainers as part of the fix.
    "fix_plan.json",
    "response.txt",
)


def _exclude_our_scaffolding(target: Path) -> None:
    """Ignore our own files locally, without touching the project's .gitignore.

    ``.git/info/exclude`` is per-clone and never committed, so the repository's
    own ignore rules stay exactly as its maintainers wrote them — a diff to
    .gitignore would be precisely the drive-by change a reviewer rejects.
    """
    exclude = target / ".git" / "info" / "exclude"
    if not exclude.parent.exists():
        return
    try:
        current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        missing = [p for p in _SCAFFOLDING if p not in current]
        if missing:
            exclude.write_text(
                current.rstrip("\n") + "\n" + "\n".join(missing) + "\n", encoding="utf-8"
            )
    except OSError:
        return


def _branch_for_issue(issue: Issue) -> str:
    return f"mergepath/issue-{issue.github_number}-{slugify(issue.title or 'fix')}"


def _branch_for_no_brainer(nb: NoBrainerOpportunity) -> str:
    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    type_slug = (nb.type or "docs").replace("_", "-")
    return f"mergepath/no-brainer-{type_slug}-{ts}"


def _pristine_base(target: Path) -> str | None:
    """The clone's untouched starting commit, whatever the default branch is."""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "upstream/HEAD"):
        rc, out, _ = _git(target, "rev-parse", "--verify", "--quiet", ref)
        if rc == 0 and out.strip():
            return out.strip()
    return None


def reset_to_base(target: Path) -> str | None:
    """Return the checkout to its pristine state before a new patch is written.

    Clones are reused across issues. Without this, the previous issue's edits
    were still sitting in the working tree when the next patch was generated,
    and both ended up in one commit — the drive-by change that gets a pull
    request closed. Our own scaffolding is excluded, so the expensive per-repo
    virtualenv survives and does not have to be rebuilt every run.
    """
    base = _pristine_base(target)
    if not base:
        return None
    _exclude_our_scaffolding(target)
    _git(target, "reset", "-q", "--hard", base)
    # `git clean -fd` leaves ignored paths alone, and info/exclude has already
    # marked ours as ignored; the explicit -e flags say so out loud.
    _git(
        target, "clean", "-qfd",
        "-e", ".mergepath-venv", "-e", ".mergepath-install-ok", "-e", ".mergepath-install-tmp",
    )
    return base


def _commit_local(target: Path, branch: str, message: str, run_id: int) -> str | None:
    """Return a local commit SHA without mutating any remote."""
    _exclude_our_scaffolding(target)
    _git(target, "checkout", "-B", branch)
    # Re-anchor the branch on the pristine base before staging. A clone is
    # reused across issues, so `checkout -B` inherited whatever the previous
    # run left on HEAD — including, on Python repos, a commit of our own
    # virtualenv. GitHub rejects the push for oversized blobs anywhere in the
    # pushed history, so a stale ancestor kills a perfectly good fix. This is
    # a mixed reset: HEAD and index move to base, the working tree (the patch
    # itself) is untouched, and one clean commit carries exactly our change.
    base = _pristine_base(target)
    if base:
        _git(target, "reset", "-q", base)
    _git(target, "add", "-A")
    # Belt and braces: if a scaffolding path was already tracked in base, the
    # exclude file cannot help — drop it from the index explicitly.
    for path in (".mergepath-venv", ".mergepath-install-tmp", ".mergepath-install-ok"):
        _git(target, "reset", "-q", "--", path)
    rc, _, _ = _git(target, "diff", "--cached", "--quiet")
    if rc == 0:
        # no changes staged; nothing to commit
        emit_log(run_id, "warn", "no changes to commit", stage="push_branch")
        return None
    rc, _, err = _git(target, "-c", "user.email=mergepath@local",
                      "-c", "user.name=Mergepath",
                      "commit", "-m", message)
    if rc != 0:
        emit_log(run_id, "warn", f"commit failed: {err[:200]}", stage="push_branch")
        return None
    rc, sha, _ = _git(target, "rev-parse", "HEAD")
    sha = sha.strip()
    return sha or None


def push_branch_to_fork(repo: Repository, branch: str, *, pat: str | None = None) -> str:
    """Push a locally prepared branch to the user's fork.

    Called only from the Public Action Gateway. A branch that exists solely in
    the local checkout cannot be the head of a pull request, so this is the
    step that makes a prepared contribution reachable by GitHub. The token is
    supplied per-invocation through an HTTP header, so it never lands in the
    checkout's stored remote URL.
    """
    token = pat
    if token is None:
        db = session_scope()
        try:
            user = db.query(User).filter(User.id == repo.user_id).first()
            if user and user.github_pat_encrypted:
                try:
                    token = decrypt(user.github_pat_encrypted)
                except Exception:
                    token = None
        finally:
            db.close()
    if token is None:
        token = settings.github_token
    if not token:
        raise RuntimeError("no GitHub token available to push the contribution branch")

    target = ensure_clone(repo, pat=token)
    fork_url = f"https://github.com/{repo.fork_owner}/{repo.fork_name}.git"
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    # The local checkout is disposable (the janitor prunes it, ensure_clone
    # re-creates it empty of our work). If the branch is already on the fork,
    # the push is complete — re-pushing a branch we no longer hold locally
    # would fail with "src refspec does not match any" and kill the PR.
    local_ref, _o, _e = _git(target, "rev-parse", "--verify", f"refs/heads/{branch}")
    if local_ref != 0:
        remote_code, remote_out, _err = _git(
            target,
            "-c",
            f"http.extraheader=Authorization: Basic {auth}",
            "ls-remote",
            "--heads",
            fork_url,
            branch,
        )
        if remote_code == 0 and branch in (remote_out or ""):
            return branch
        raise RuntimeError(
            f"branch {branch} exists neither locally nor on the fork; patch must be regenerated"
        )
    code, _out, err = _git(
        target,
        "-c",
        f"http.extraheader=Authorization: Basic {auth}",
        "push",
        "--force-with-lease",
        fork_url,
        f"{branch}:{branch}",
    )
    if code != 0:
        raise RuntimeError(f"branch push failed: {err.strip()[:200]}")
    return branch


def prepare_for_issue(repo_id: int, issue_id: int, run_id: int) -> None:
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        user = db.query(User).filter(User.id == repo.user_id).first() if repo else None
        if not repo or not issue:
            return

        pat: str | None = None
        if user and user.github_pat_encrypted:
            try:
                pat = decrypt(user.github_pat_encrypted)
            except Exception:
                pat = None
        elif settings.github_token:
            pat = settings.github_token

        with repo_lock(repo_id):
            target = ensure_clone(repo, pat=pat)
            branch = _branch_for_issue(issue)
            commit_msg = f"fix: address #{issue.github_number} - {issue.title}\n\nCloses #{issue.github_number}"
            sha = _commit_local(
                target,
                branch,
                commit_msg,
                run_id=run_id,
            )

        # Persist PR row scaffold (PR not yet opened — pr_writer handles that)
        patch = (
            db.query(Patch)
            .filter(Patch.issue_id == issue_id)
            .order_by(Patch.id.desc())
            .first()
        )
        pr = (
            db.query(PullRequest)
            .filter(PullRequest.repo_id == repo.id, PullRequest.issue_id == issue.id)
            .first()
        )
        if pr is None:
            pr = PullRequest(
                repo_id=repo.id,
                issue_id=issue.id,
                patch_id=patch.id if patch else None,
                type="issue_fix",
                fork_branch_name=branch,
                fork_branch_sha=sha,
                upstream_base_branch=repo.upstream_default_branch,
                files_changed_count=len(patch.files_modified or []) if patch else 0,
                loc_added=patch.loc_added if patch else 0,
                loc_removed=patch.loc_removed if patch else 0,
                status="draft",
            )
            db.add(pr)
        else:
            pr.fork_branch_name = branch
            pr.fork_branch_sha = sha or pr.fork_branch_sha
        db.commit()
        emit_log(run_id, "info", f"prepared locally: branch {branch}", stage="prepare_branch")
        _publish_branch_now(repo, branch, run_id)
    finally:
        db.close()


def _publish_branch_now(repo: Repository, branch: str, run_id: int) -> None:
    """Push the prepared branch to the fork straight away.

    Pushing a branch is not a public action — nobody is notified, nothing
    appears on the upstream project. Deferring it to PR-open time meant the
    branch had to survive in a disposable checkout for minutes or hours; when
    the janitor pruned that clone the branch vanished and the pull request
    could never be opened (observed 2026-08-01: 6 approved PRs, 0 opened).
    """
    if not settings.github_writes_enabled:
        return
    try:
        push_branch_to_fork(repo, branch)
        emit_log(run_id, "info", f"branch pushed to fork: {branch}", stage="prepare_branch")
    except Exception as exc:  # the gateway retries at PR time
        emit_log(
            run_id,
            "warn",
            f"branch push deferred: {type(exc).__name__}: {str(exc)[:120]}",
            stage="prepare_branch",
        )


def push_for_issue(repo_id: int, issue_id: int, run_id: int) -> None:
    """Compatibility alias retained during the M2 migration."""

    prepare_for_issue(repo_id, issue_id, run_id)


def prepare_for_no_brainer(repo_id: int, nb_id: int, run_id: int) -> None:
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        nb = db.query(NoBrainerOpportunity).filter(NoBrainerOpportunity.id == nb_id).first()
        user = db.query(User).filter(User.id == repo.user_id).first() if repo else None
        if not repo or not nb:
            return
        pat: str | None = None
        if user and user.github_pat_encrypted:
            try:
                pat = decrypt(user.github_pat_encrypted)
            except Exception:
                pat = None
        elif settings.github_token:
            pat = settings.github_token

        with repo_lock(repo_id):
            target = ensure_clone(repo, pat=pat)
            branch = _branch_for_no_brainer(nb)
            commit_msg = f"docs({nb.type}): {nb.summary}\n"
            sha = _commit_local(
                target,
                branch,
                commit_msg,
                run_id=run_id,
            )

        patch = db.query(Patch).filter(Patch.no_brainer_id == nb.id).order_by(Patch.id.desc()).first()
        pr = (
            db.query(PullRequest)
            .filter(PullRequest.repo_id == repo.id, PullRequest.no_brainer_id == nb.id)
            .first()
        )
        if pr is None:
            pr = PullRequest(
                repo_id=repo.id,
                no_brainer_id=nb.id,
                patch_id=patch.id if patch else None,
                type="no_brainer",
                fork_branch_name=branch,
                fork_branch_sha=sha,
                upstream_base_branch=repo.upstream_default_branch,
                status="draft",
            )
            db.add(pr)
        else:
            pr.fork_branch_name = branch
            pr.fork_branch_sha = sha or pr.fork_branch_sha
        db.commit()
        emit_log(run_id, "info", f"prepared locally: branch {branch}", stage="prepare_branch")
    finally:
        db.close()


def push_for_no_brainer(repo_id: int, nb_id: int, run_id: int) -> None:
    """Compatibility alias retained during the M2 migration."""

    prepare_for_no_brainer(repo_id, nb_id, run_id)
