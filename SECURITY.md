# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's private reporting:
**Security → Report a vulnerability** on this repository. Include a description, reproduction steps
and the affected version. You can expect an initial response within a few days.

## Scope and design notes

- The plugin makes outbound HTTPS requests to Yahoo Finance and, to check for updates, to GitHub; it has
  no network listener.
- **Updates are signed.** Release files are signed offline with an ed25519 key (`ssh-keygen -Y sign`,
  namespace `swiftbar-prices`). The matching public key is embedded in the plugin, and a downloaded update is
  installed only if its signature verifies, it is a newer version than the installed one (no downgrades) and
  it is valid Python for the tagged version. The previous version is kept in
  `~/.cache/swiftbar_prices.previous.py`. A compromised GitHub account alone cannot ship code to users; the
  private key never leaves the maintainer's machine.
- Subprocesses (`curl`, `osascript`, `afplay`) are called with argument lists, never via a shell.
- Tickers, icons and currency codes are validated or sanitized before use in menu lines and
  AppleScript; AppleScript string literals are escaped (quotes, backslashes and every control or line-separator
  character).
- SwiftBar has no escaping inside `paramN="..."`, so every value placed in a click action is checked and refused if
  it contains a quote, pipe, backslash or non-printable character. Notification sound names must match
  `[A-Za-z0-9 _-]{1,40}` (a name in `/System/Library/Sounds`, never a path).
- Config and cache files (which reveal holdings) are written with mode `0600`.
- Never commit your `~/.config/swiftbar_prices.json`; it is outside the repository by design.
