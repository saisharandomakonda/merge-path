"""GitHub client wrapper.

We use httpx + raw REST instead of PyGithub directly so we have full control
over rate-limit handling, retries, and offline mocking. (PyGithub stays in
the dep list per spec; if a future feature wants it, it can import here.)

The client centralises:
  - PAT resolution (DB encrypted PAT > env GITHUB_TOKEN > anonymous)
  - Exponential backoff on 5xx + transient errors
  - Wait-until-reset on primary rate limit
  - Translation of HTTP status into our canonical error codes
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings
from app.db.models import User
from app.services.write_controls import GitHubWritesDisabledError, require_github_write
from app.utils.crypto import decrypt
from app.utils.logging import get_logger

_log = get_logger(__name__)

_BASE = "https://api.github.com"
_UA = f"Mergepath/{settings.app_version}"

# GitHub's anonymous REST allowance. An authenticated token gets 5,000/hour, so
# seeing this ceiling means our credential was not accepted at all.
ANONYMOUS_HOURLY_LIMIT = 60
# The shortest pipeline stage budget is 30s; a longer nap inside a request
# turns a survivable pause into a hard stage failure.
_MAX_RATE_LIMIT_SLEEP_SECONDS = 20


def _is_anonymous_quota(headers: Any) -> bool:
    try:
        return int(headers.get("X-RateLimit-Limit", 0)) <= ANONYMOUS_HOURLY_LIMIT
    except (TypeError, ValueError):
        return False


class GitHubError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


@dataclass
class _Resp:
    status: int
    body: Any
    headers: dict[str, str]


class GitHubClient:
    """Synchronous GitHub REST wrapper.

    Use ``GitHubClient.for_user(user)`` from request handlers — this resolves
    the PAT (DB > env). For anonymous calls, instantiate with no args.
    """

    def __init__(
        self,
        pat: str | None = None,
        *,
        max_retries: int = 3,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.pat = pat
        self.max_retries = max_retries
        self.timeout = timeout
        self._client = client

    # -- factories --------------------------------------------------------

    @classmethod
    def for_user(cls, user: User | None) -> GitHubClient:
        pat: str | None = None
        if user and user.github_pat_encrypted:
            try:
                pat = decrypt(user.github_pat_encrypted)
            except Exception as exc:  # pragma: no cover
                _log.warning("PAT decrypt failed: %s", exc)
        if not pat and settings.github_token:
            pat = settings.github_token
        return cls(pat=pat)

    # -- low level --------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": _UA,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.pat:
            headers["Authorization"] = f"Bearer {self.pat}"
        return headers

    def _client_or_new(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        return httpx.Client(base_url=_BASE, timeout=self.timeout)

    def _request(self, method: str, path: str, *, params: dict | None = None, json: Any = None) -> _Resp:
        normalized_method = method.upper()
        if normalized_method not in {"GET", "HEAD", "OPTIONS"}:
            try:
                require_github_write(f"{normalized_method} {path}")
            except GitHubWritesDisabledError as exc:
                raise GitHubError(
                    "github_writes_disabled",
                    "External GitHub writes are disabled for this process",
                    status=409,
                    details={"action": exc.action},
                ) from None
        client = self._client_or_new()
        owns = self._client is None
        backoffs = [2, 8, 30]
        last_exc: Exception | None = None
        # Rate-limit waits are budgeted separately from transport retries so a
        # long quota window does not eat the attempts meant for flaky networks.
        rate_limit_waits = 0
        max_rate_limit_waits = 10
        try:
            attempt = 0
            while attempt <= self.max_retries:
                try:
                    r = client.request(method, path, params=params, json=json, headers=self._headers())
                except (httpx.TransportError, httpx.TimeoutException) as exc:
                    last_exc = exc
                    if attempt >= self.max_retries:
                        raise GitHubError("network_error", str(exc), status=502) from exc
                    time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
                    attempt += 1
                    continue

                if r.status_code == 401:
                    raise GitHubError("pat_invalid", "GitHub rejected the PAT", status=400)
                if r.status_code == 403:
                    remaining = r.headers.get("X-RateLimit-Remaining")
                    reset = r.headers.get("X-RateLimit-Reset")
                    # An expired or revoked token is not rejected with 401 — the
                    # request is simply treated as anonymous, and anonymous gets
                    # 60 requests an hour instead of 5,000. The quota is spent
                    # in seconds, and every caller then sleeps for a reset that
                    # is up to an hour away. On 2026-08-07 that stalled every
                    # pipeline run at `preflight exceeded 30s` for a full day,
                    # with nothing in the logs naming the dead credential.
                    # Waiting cannot help here, so say what is actually wrong.
                    if _is_anonymous_quota(r.headers):
                        # Seen twice, from opposite causes: an expired token,
                        # and (2026-08-07) a fully-scoped token on an account
                        # GitHub had restricted — same 60/h ceiling, same
                        # symptom. Name both, because a replacement token fixes
                        # only one of them and we wasted a cycle assuming it.
                        raise GitHubError(
                            "pat_invalid",
                            "GitHub is applying the anonymous 60/h quota: the token is "
                            "expired or revoked, or the account itself is restricted",
                            status=401,
                        )
                    if remaining == "0" and reset:
                        if rate_limit_waits >= max_rate_limit_waits:
                            raise GitHubError(
                                "rate_limited",
                                "GitHub REST quota exhausted; giving up after bounded waits",
                                status=429,
                            )
                        wait = max(0, int(reset) - int(time.time())) + 2
                        _log.warning("rate-limited; sleeping %ss", wait)
                        # Never sleep past a caller's stage budget: the shortest
                        # is 30s, and a 60s nap turned a recoverable pause into
                        # a hard stage failure.
                        time.sleep(min(wait, _MAX_RATE_LIMIT_SLEEP_SECONDS))
                        rate_limit_waits += 1
                        continue
                    retry_after = r.headers.get("Retry-After")
                    if retry_after:
                        if rate_limit_waits >= max_rate_limit_waits:
                            raise GitHubError(
                                "rate_limited",
                                "GitHub secondary rate limit persists; giving up",
                                status=429,
                            )
                        time.sleep(min(int(retry_after) + 5, 60))
                        rate_limit_waits += 1
                        continue
                    # A 403 with no rate-limit headers is usually about THIS
                    # resource — a locked conversation, an archived repo, a
                    # blocked account — not a global throttle. Keeping GitHub's
                    # own words is what lets the outbox tell those apart:
                    # treating every one of them as a rate limit paused the
                    # whole queue for 20 minutes at a time (2026-08-04).
                    try:
                        detail = (r.json() or {}).get("message") if r.content else None
                    except Exception:
                        detail = None
                    raise GitHubError("forbidden", str(detail or "GitHub forbidden"), status=403)
                if r.status_code == 404:
                    raise GitHubError("repo_not_found", "GitHub returned 404", status=404)
                if r.status_code >= 500:
                    if attempt >= self.max_retries:
                        raise GitHubError("upstream_5xx", f"GitHub {r.status_code}", status=502)
                    time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
                    attempt += 1
                    continue

                try:
                    body = r.json() if r.content else None
                except Exception:
                    body = None
                if r.status_code >= 400:
                    msg = (body or {}).get("message") if isinstance(body, dict) else r.text
                    raise GitHubError("github_error", msg or f"HTTP {r.status_code}", status=r.status_code)
                return _Resp(status=r.status_code, body=body, headers=dict(r.headers))
            # exhausted
            raise GitHubError("network_error", str(last_exc) if last_exc else "exhausted", status=502)
        finally:
            if owns:
                client.close()

    # -- high-level helpers -----------------------------------------------

    def get_authenticated_user(self) -> dict[str, Any]:
        return self._request("GET", "/user").body or {}

    def credential_health(self) -> dict[str, Any]:
        """One cheap call that says whether GitHub still accepts our token.

        ``/rate_limit`` does not itself consume quota, and its reported ceiling
        is the giveaway: 60/hour means GitHub is treating us as anonymous.
        Every other symptom of that — stage timeouts, empty sweeps, zero
        output — is downstream noise.

        Two very different faults share that ceiling, and only one of them is
        fixable with a new token, so we go one probe further. A dead token gets
        401 from ``/user``; a *restricted account* still authenticates (GitHub
        even names the user id in the throttle message) but is capped at the
        anonymous tier anyway. On 2026-08-07 we replaced a perfectly good
        token because the message didn't make this distinction.
        """
        try:
            body = self._request("GET", "/rate_limit").body or {}
        except GitHubError as exc:
            return {"ok": False, "reason": exc.code, "limit": None}
        core = ((body.get("resources") or {}).get("core") or {})
        limit = core.get("limit")
        remaining = core.get("remaining")
        if not isinstance(limit, int):
            return {"ok": False, "reason": "unreadable_rate_limit", "limit": None}
        if limit <= ANONYMOUS_HOURLY_LIMIT:
            return {
                "ok": False,
                "reason": self._anonymous_ceiling_cause(),
                "limit": limit,
                "remaining": remaining,
            }
        return {"ok": True, "reason": None, "limit": limit, "remaining": remaining}

    def _anonymous_ceiling_cause(self) -> str:
        """token_expired or account_restricted — different fixes, different urgency.

        ``/user`` with a genuinely dead token gets an actual HTTP 401, which
        this client maps to ``pat_invalid`` with status=400. A restricted
        account authenticates fine but is throttled at the anonymous tier, so
        ``/user`` comes back 403-with-anonymous-headers — which the request
        layer surfaces as the synthesized status=401 — or even plain 200 when
        a sliver of quota remains. Only the true 401 implicates the token.
        """
        try:
            self._request("GET", "/user")
        except GitHubError as exc:
            if exc.status == 400 and exc.code == "pat_invalid":
                return "token_expired"
            return "account_restricted"
        return "account_restricted"

    def get_repo(self, full_name: str) -> dict[str, Any]:
        return self._request("GET", f"/repos/{full_name}").body or {}

    def list_notifications(
        self, *, since: str | None = None, all_flag: bool = False, per_page: int = 50
    ) -> list[dict[str, Any]]:
        """Read the authenticated user's notification threads.

        This is the only trigger available for repositories we do not own —
        webhooks require admin rights on the upstream repo, so an @-mention or
        a reply reaches us here (WP-ingress / architecture layer 1).
        """
        params: dict[str, Any] = {"per_page": per_page, "all": str(all_flag).lower()}
        if since:
            params["since"] = since
        r = self._request("GET", "/notifications", params=params)
        return r.body or []

    def get_readme(self, full_name: str) -> str | None:
        try:
            r = self._request("GET", f"/repos/{full_name}/readme")
        except GitHubError:
            return None
        if not r.body:
            return None
        if isinstance(r.body, dict) and r.body.get("encoding") == "base64":
            import base64

            try:
                return base64.b64decode(r.body.get("content", "")).decode("utf-8", errors="replace")
            except Exception:
                return None
        return None

    def get_file(self, full_name: str, path: str) -> str | None:
        try:
            r = self._request("GET", f"/repos/{full_name}/contents/{path}")
        except GitHubError:
            return None
        if isinstance(r.body, dict) and r.body.get("encoding") == "base64":
            import base64

            try:
                return base64.b64decode(r.body.get("content", "")).decode("utf-8", errors="replace")
            except Exception:
                return None
        return None

    def get_issue(self, full_name: str, number: int) -> dict[str, Any]:
        return self._request("GET", f"/repos/{full_name}/issues/{number}").body or {}

    def list_issue_comments(
        self,
        full_name: str,
        number: int,
        *,
        max_pages: int = 3,
        per_page: int = 100,
    ) -> list[dict[str, Any]]:
        """Comments on an issue (or PR — PRs are issues). Includes
        `author_association` and `created_at` per the GitHub schema."""
        out: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            r = self._request(
                "GET",
                f"/repos/{full_name}/issues/{number}/comments",
                params={"per_page": per_page, "page": page},
            )
            items = r.body or []
            out.extend(items)
            if len(items) < per_page:
                break
        return out

    def list_open_issues(self, full_name: str, *, max_pages: int = 3, per_page: int = 50) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            r = self._request(
                "GET",
                f"/repos/{full_name}/issues",
                params={"state": "open", "per_page": per_page, "page": page},
            )
            items = r.body or []
            # GitHub returns PRs in /issues; filter them out by absence of "pull_request" key
            filtered = [i for i in items if "pull_request" not in i]
            out.extend(filtered)
            if len(items) < per_page:
                break
        return out

    def list_merged_prs(self, full_name: str, *, count: int = 40) -> list[dict[str, Any]]:
        per_page = min(count, 100)
        r = self._request(
            "GET",
            f"/repos/{full_name}/pulls",
            params={"state": "closed", "sort": "updated", "direction": "desc", "per_page": per_page},
        )
        items = r.body or []
        merged = [p for p in items if p.get("merged_at")]
        return merged[:count]

    def list_recent_commits(self, full_name: str, *, count: int = 30) -> list[dict[str, Any]]:
        r = self._request("GET", f"/repos/{full_name}/commits", params={"per_page": min(count, 100)})
        return r.body or []

    def list_releases(self, full_name: str, *, count: int = 30) -> list[dict[str, Any]]:
        r = self._request("GET", f"/repos/{full_name}/releases", params={"per_page": min(count, 100)})
        return r.body or []

    def list_workflow_runs(self, full_name: str, *, count: int = 30) -> list[dict[str, Any]]:
        try:
            r = self._request(
                "GET",
                f"/repos/{full_name}/actions/runs",
                params={"per_page": min(count, 100)},
            )
        except GitHubError:
            return []
        body = r.body if isinstance(r.body, dict) else {}
        return body.get("workflow_runs", []) or []

    def list_open_pulls_count(self, full_name: str) -> int:
        r = self._request(
            "GET", f"/repos/{full_name}/pulls", params={"state": "open", "per_page": 1}
        )
        # we don't get a total directly; fall back to len + Link header parsing
        body = r.body or []
        link = r.headers.get("link") or r.headers.get("Link")
        if link:
            import re

            m = re.search(r'<[^>]*[?&]page=(\d+)[^>]*>; rel="last"', link)
            if m:
                return int(m.group(1))
        return len(body)

    def get_issue_comment(self, full_name: str, comment_id: int) -> dict[str, Any]:
        """Read one issue comment. A 404 means it was deleted or hidden."""
        return self._request("GET", f"/repos/{full_name}/issues/comments/{comment_id}").body or {}

    def create_issue_comment(self, full_name: str, issue_number: int, body: str) -> dict[str, Any]:
        return self._request(
            "POST", f"/repos/{full_name}/issues/{issue_number}/comments", json={"body": body}
        ).body or {}

    def create_pull(
        self,
        full_name: str,
        *,
        title: str,
        body: str,
        head: str,
        base: str,
        maintainer_can_modify: bool = True,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/repos/{full_name}/pulls",
            json={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "maintainer_can_modify": maintainer_can_modify,
            },
        ).body or {}

    def list_pulls_by_head(self, full_name: str, head: str) -> list[dict[str, Any]]:
        r = self._request("GET", f"/repos/{full_name}/pulls", params={"head": head, "state": "all"})
        return r.body or []

    def get_pull(self, full_name: str, number: int) -> dict[str, Any]:
        return self._request("GET", f"/repos/{full_name}/pulls/{number}").body or {}

    def list_pull_comments(self, full_name: str, number: int) -> list[dict[str, Any]]:
        r = self._request("GET", f"/repos/{full_name}/issues/{number}/comments")
        return r.body or []

    def list_pull_reviews(self, full_name: str, number: int) -> list[dict[str, Any]]:
        r = self._request("GET", f"/repos/{full_name}/pulls/{number}/reviews")
        return r.body or []

    def fork_repo(self, full_name: str, *, default_branch_only: bool = True) -> dict[str, Any]:
        """POST /repos/{full}/forks. Idempotent on GitHub side."""
        return self._request(
            "POST",
            f"/repos/{full_name}/forks",
            json={"default_branch_only": default_branch_only},
        ).body or {}

    def search_repositories(
        self,
        query: str,
        *,
        sort: str = "updated",
        order: str = "desc",
        per_page: int = 50,
        page: int = 1,
    ) -> dict[str, Any]:
        """Hit GET /search/repositories. Caller builds the qualifier string."""
        r = self._request(
            "GET",
            "/search/repositories",
            params={"q": query, "sort": sort, "order": order, "per_page": per_page, "page": page},
        )
        body = r.body if isinstance(r.body, dict) else {}
        return {
            "total_count": body.get("total_count", 0),
            "items": body.get("items", []) or [],
        }
