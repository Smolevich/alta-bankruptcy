#!/bin/sh
# Opt-in: point this clone's git hooks at .githooks (pre-push runs docs-guard).
set -e
cd "$(git rev-parse --show-toplevel)"
current=$(git config --get core.hooksPath || true)
if [ -n "$current" ] && [ "$current" != ".githooks" ]; then
	echo "core.hooksPath is already '$current'; not changing it" >&2
	exit 1
fi
git config core.hooksPath .githooks
echo "hooks installed: .githooks/pre-push runs scripts/check-docs.mjs --push"
