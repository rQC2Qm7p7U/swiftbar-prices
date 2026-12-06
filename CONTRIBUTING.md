# Contributing

Thanks for your interest! Bug reports, ideas and pull requests are welcome.

## Getting started

1. Fork and clone the repository.
2. Run the tests: `python3 -m unittest discover -s tests -v` (no dependencies needed).
3. Lint, format and type-check: `pip install ruff mypy && ruff check . && ruff format . && mypy prices.1m.py`
4. Coverage (CI fails below 90%): `pip install coverage && coverage run -m unittest discover -s tests && coverage report`
5. To try changes in SwiftBar, run `./install.sh` and refresh the plugin.

## Guidelines

- Keep the plugin a **single file** with **no third-party dependencies** (Python 3.9+ and system `curl`).
- Never invoke a shell; pass argument lists to `subprocess`.
- Validate or sanitize anything user-supplied or fetched before printing it into a menu line.
- Add or update tests for behavior changes; keep the network, dialogs, notifications and sounds mocked in tests.
- Add type hints to new functions (`mypy` runs in CI); the code must still run on Python 3.9, so no `match` and no
  runtime use of `X | Y` outside annotations.
- Menu commands are small functions registered with `@command` / `@ticker_command`; add new ones that way and add
  their menu line in `print_settings`. Every new user-visible string needs `ru`, `sr` and `ro` translations
  (a test checks that the key sets and placeholders match).
- Unexpected errors go to the log with `log(...)`, never into a silent `except: pass`.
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
3. Run `./scripts/release.sh`. It checks that everything is pushed and the changelog has the version, runs the
   tests, signs `prices.1m.py` (asks for the key passphrase), creates the release with the file and its `.sig`
   (notes come from the changelog), then downloads the release and verifies the signature. The key is read from
   `~/swiftbar_prices_github_release_key`, or from `$RELEASE_KEY`.

A release without the `.sig` is never offered to users. Manually, the script does:
`ssh-keygen -Y sign -f <key> -n swiftbar-prices prices.1m.py`, then
`gh release create vX.Y.Z prices.1m.py prices.1m.py.sig --target main`.
