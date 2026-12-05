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
