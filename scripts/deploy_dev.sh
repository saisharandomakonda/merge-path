#!/usr/bin/env bash
# Deploy the dev box (EC2 i-046dbc872519fad8b, /opt/mergepath-dev) from the
# tracked branch and restart the three services.
#
# Why this exists as a script rather than an ad-hoc command: the box has no git
# credential helper, so a bare `git fetch` fails with "could not read Username
# for 'https://github.com'". Chained behind `&&` that failure was invisible —
# `git reset --hard origin/<branch>` then quietly re-applied the last ref that
# had been fetched successfully, so deploys appeared to succeed while the box
# stayed on stale code for hours. The token is read from .env at run time and
# passed through a callback helper, so it never lands in .git/config or a log.
#
# Usage (on the box):  bash scripts/deploy_dev.sh [branch]
set -euo pipefail

BRANCH="${1:-claude/dev-northstar}"
ROOT=/opt/mergepath-dev
export HOME=/root

cd "$ROOT"

GITHUB_TOKEN=$(grep -E '^GITHUB_TOKEN=' .env | cut -d= -f2- | tr -d '"')
export GITHUB_TOKEN
if [ -z "$GITHUB_TOKEN" ]; then
  echo "deploy: GITHUB_TOKEN missing from $ROOT/.env" >&2
  exit 1
fi

# The deploy checkout is not a workspace clone; a third-party 'upstream' remote
# here is leftover contamination and makes `git fetch upstream` pull a stranger's
# repository into the deploy tree.
if git remote get-url upstream >/dev/null 2>&1; then
  git remote remove upstream
fi

HELPER='!f() { echo username=x-access-token; echo password=$GITHUB_TOKEN; }; f'
git -c credential.helper="$HELPER" fetch origin "$BRANCH"
git reset --hard FETCH_HEAD

echo "deployed: $(git log --oneline -1)"

systemctl restart mergepath-dev-api mergepath-dev-worker mergepath-dev-outbox
sleep 12
systemctl is-active mergepath-dev-api mergepath-dev-worker mergepath-dev-outbox

# Prove the API came back rather than assuming it did.
curl -fsS -o /dev/null -w 'pulse/summary: %{time_total}s (%{http_code})\n' \
  http://localhost:8010/api/v1/pulse/summary
