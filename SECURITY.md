# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's private reporting:
**Security → Report a vulnerability** on this repository. Include a description, reproduction steps
and the affected version. You can expect an initial response within a few days.

## Scope and design notes

- The plugin makes outbound HTTPS requests to Yahoo Finance only; it has no network listener.
- Subprocesses (`curl`, `osascript`, `afplay`) are called with argument lists, never via a shell.
- Tickers, icons and currency codes are validated or sanitized before use in menu lines and
  AppleScript; AppleScript string literals are escaped.
- Config and cache files (which reveal holdings) are written with mode `0600`.
- Never commit your `~/.config/swiftbar_prices.json`; it is outside the repository by design.
