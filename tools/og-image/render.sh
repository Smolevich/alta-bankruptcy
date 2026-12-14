#!/usr/bin/env bash
# Renders the link-preview images (1200x630 PNG) from og.html with headless Chrome.
# Needs Google Chrome and the PT Serif font (bundled with macOS). Run from the repo root.
set -euo pipefail

CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
TEMPLATE="file://$(pwd)/tools/og-image/og.html"

render() {
	"$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
		--window-size=1200,630 --screenshot="public/$2" "$TEMPLATE#$1" 2>/dev/null
}

render ru og.png
render en og-en.png
render sr og-sr.png
