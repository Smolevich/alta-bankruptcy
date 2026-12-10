#!/bin/sh
# Opt-in: install the docs-guard pre-push hook into this clone's git directory (shared by its worktrees).
# The hook and the checker are copied into .git/docs-guard/ rather than used from the working tree, so the
# check still runs when an old branch without them is checked out. Run again after either file changes.
# core.hooksPath replaces .git/hooks, so hooks kept there stop running.
set -e
root=$(git rev-parse --show-toplevel)
common=$(cd "$root" && cd "$(git rev-parse --git-common-dir)" && pwd)
current=$(git config --get core.hooksPath || true)
if [ -n "$current" ] && [ "$current" != "$common/docs-guard" ] && [ "$current" != ".githooks" ]; then
	echo "core.hooksPath is already '$current'; not changing it" >&2
	exit 1
fi
# The copied checker resolves pdf-lib from node_modules beside the git directory, i.e. in the main clone.
if [ ! -d "$(dirname "$common")/node_modules/pdf-lib" ]; then
	echo "run npm ci in $(dirname "$common") first: the check needs pdf-lib" >&2
	exit 1
fi
mkdir -p "$common/docs-guard"
cp "$root/.githooks/pre-push" "$root/scripts/check-docs.mjs" "$common/docs-guard/"
chmod +x "$common/docs-guard/pre-push"
git config core.hooksPath "$common/docs-guard"
echo "docs-guard pre-push installed in $common/docs-guard"
