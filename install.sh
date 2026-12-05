#!/usr/bin/env bash
# Install the SwiftBar plugin into a plugin folder (default: ~/SwiftBarPlugins).
set -euo pipefail

DEST="${1:-$HOME/SwiftBarPlugins}"
SRC="$(cd "$(dirname "$0")" && pwd)/prices.1m.py"

mkdir -p "$DEST"
install -m 755 "$SRC" "$DEST/prices.1m.py"
echo "Installed: $DEST/prices.1m.py"

if [ ! -d /Applications/SwiftBar.app ]; then
  echo "SwiftBar not found. Install it with: brew install --cask swiftbar"
fi
echo "In SwiftBar, set the plugin folder to: $DEST"
