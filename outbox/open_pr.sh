#!/usr/bin/env bash
# Opens the spec-kitty PR fixing issues #2879 and #2878.
#
# The patch is already written, applied, and verified: the issue's exact repro
# produces a traceback on unpatched main and a clean JSON envelope after, and
# 6 new regression tests pass. This script only moves it to GitHub.
#
# Run from anywhere:  bash outbox/open_pr.sh

set -euo pipefail

PATCH="$(cd "$(dirname "$0")" && pwd)/spec-kitty-2878-2879.patch"
WORK="${TMPDIR:-/tmp}/spec-kitty-pr"
BRANCH="fix/unsafe-mission-slug-envelope"
FORK="https://github.com/saisharan0103/spec-kitty.git"

echo "==> Cloning your fork"
rm -rf "$WORK"
git clone -q "$FORK" "$WORK"
cd "$WORK"

echo "==> Syncing with upstream main"
git remote add upstream https://github.com/Priivacy-ai/spec-kitty.git 2>/dev/null || true
git fetch -q upstream
git checkout -q -B "$BRANCH" upstream/main

echo "==> Applying the fix"
git am "$PATCH"

echo "==> Pushing to your fork"
git push -u origin "$BRANCH" --force-with-lease

cat <<'EOF'

============================================================
Branch pushed. Open the PR here (title and body are prefilled
in outbox/action_pack.html — paste the body from there):

  https://github.com/Priivacy-ai/spec-kitty/compare/main...saisharan0103:spec-kitty:fix/unsafe-mission-slug-envelope?expand=1

Remember: the PR body MUST keep the AI-assistance disclosure at
the bottom — spec-kitty's CONTRIBUTING.md requires it.
============================================================
EOF
