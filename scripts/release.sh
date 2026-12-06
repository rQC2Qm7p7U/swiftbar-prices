#!/usr/bin/env bash
# Publish the version that is currently in prices.1m.py as a signed GitHub release.
#   ./scripts/release.sh
# Prerequisites: everything committed and pushed to main, `gh` logged in, the signing key available.
# The private key is read from $RELEASE_KEY (default: ~/swiftbar_prices_github_release_key); ssh-keygen asks for
# its passphrase.
set -euo pipefail
cd "$(dirname "$0")/.."

KEY="${RELEASE_KEY:-$HOME/swiftbar_prices_github_release_key}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' prices.1m.py)"
TAG="v$VERSION"
NS="swiftbar-prices"

die() { echo "✗ $*" >&2; exit 1; }

[ -f "$KEY" ] || die "signing key not found: $KEY (set RELEASE_KEY=/path/to/key)"
[ -n "$VERSION" ] || die "could not read __version__ from prices.1m.py"
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "switch to the main branch first"
[ -z "$(git status --porcelain)" ] || die "uncommitted changes: commit and push them first"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || die "local main differs from origin/main: push or pull first"
gh release view "$TAG" >/dev/null 2>&1 && die "release $TAG already exists: bump the version first"
grep -q "^## \[$VERSION\]" CHANGELOG.md || die "CHANGELOG.md has no section for $VERSION"

echo "→ tests"
python3 -m unittest discover -s tests -q

NOTES="$(mktemp)"
trap 'rm -f "$NOTES" prices.1m.py.sig' EXIT
awk -v v="$VERSION" '$0 ~ "^## \\[" v "\\]" {on=1; next} /^## \[/ {on=0} on' CHANGELOG.md > "$NOTES"

echo "→ signing $TAG (enter the key passphrase)"
rm -f prices.1m.py.sig
ssh-keygen -Y sign -f "$KEY" -n "$NS" prices.1m.py

echo "→ publishing"
gh release create "$TAG" prices.1m.py prices.1m.py.sig --target main --title "$TAG" --notes-file "$NOTES"

echo "→ verifying the published files"
CHECK="$(mktemp -d)"
gh release download "$TAG" -D "$CHECK"
cmp "$CHECK/prices.1m.py" prices.1m.py || die "published file differs from the repository"
python3 - "$CHECK" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("plugin", "prices.1m.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
d = sys.argv[1]
ok = mod.verify_signature(open(f"{d}/prices.1m.py", "rb").read(), open(f"{d}/prices.1m.py.sig", "rb").read())
sys.exit(0 if ok else 1)
PY
rm -rf "$CHECK"
echo "✓ $TAG is published and the signature verifies against the key embedded in the plugin"
