# Contributing

Thanks for your interest! Bug reports, ideas and pull requests are welcome.

## Getting started

1. Fork and clone the repository.
2. Run the tests: `python3 -m unittest discover -s tests -v` (no dependencies needed).
3. Lint: `pip install ruff && ruff check .`
4. To try changes in SwiftBar, run `./install.sh` and refresh the plugin.

## Guidelines

- Keep the plugin a **single file** with **no third-party dependencies** (Python 3.9+ and system `curl`).
- Never invoke a shell; pass argument lists to `subprocess`.
- Validate or sanitize anything user-supplied or fetched before printing it into a menu line.
- Add or update tests for behavior changes; keep the network mocked in tests.
- Update `CHANGELOG.md` under "Unreleased".
- Use clear, imperative commit messages (e.g. "Add 5-day sparkline").

## Pull requests

Describe the problem and the approach, link related issues, and make sure CI is green.
By contributing you agree that your work is released under the [MIT License](LICENSE).
Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Releasing (maintainer)

The plugin updates itself only from **signed** releases (see [SECURITY.md](SECURITY.md)). The private signing
key stays on the maintainer's machine; its public half is `RELEASE_PUBKEY` in `prices.1m.py`.

1. Bump the version in `prices.1m.py` (header and `__version__`) and move the changelog entries under it.
2. Run the tests, commit and push to `main`.
3. Sign the file (asks for the key's passphrase):
   `ssh-keygen -Y sign -f /path/to/release_key -n swiftbar-prices prices.1m.py` → writes `prices.1m.py.sig`.
4. Tag and create the release with **both** files attached (a release without the `.sig` is never offered to users):
   `git tag vX.Y.Z && git push origin vX.Y.Z`
   `gh release create vX.Y.Z prices.1m.py prices.1m.py.sig --title vX.Y.Z --notes-file notes.md`
5. Check it: `ssh-keygen -Y verify -f <(echo 'release namespaces="swiftbar-prices" <public key>') -I release -n swiftbar-prices -s prices.1m.py.sig < prices.1m.py`
