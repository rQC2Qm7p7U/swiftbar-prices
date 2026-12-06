# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.6.1] - 2026-12-06

### Fixed
- The cache no longer keeps prices of tickers that were removed from the settings (or replaced by an import).

## [1.6.0] - 2026-12-06

### Added
- *Export settings …* and *Import settings …* in the settings menu. The export is a JSON file (private, mode `0600`);
  an import is validated and sanitized like a hand-edited config, refuses files that are not settings, asks for
  confirmation and keeps a copy of the previous settings in `~/.cache/swiftbar_prices.config.previous.json`.
- Under the portfolio total the menu now lists the exchange rates used for positions in other currencies
  (`↳ Converted to USD at: 1 EUR = $1.1000, 1 GBP = $1.2500`), so it is clear that the total is converted.

### Fixed
- If the settings name a language the plugin does not have (a typo, a hand edit or an imported file), the menu now
  follows the system language instead of keeping the invalid value.

## [1.5.2] - 2026-12-06

### Fixed
- For tickers priced in another currency, the settings submenu showed the average buy price and the "Remove level"
  entries in dollars, and the buy-price dialog said `$`. They now use the ticker's own currency.

### Changed
- Internal: constants are grouped together, the module docstring lists the sections of the file, the menu-command and
  dialog sections are labelled, and comments that the formatter had moved around are back next to their code.

## [1.5.1] - 2026-12-06

### Security
- Hardening, no known exploit: values placed in a menu click action (`paramN="..."`) are refused if they contain a
  quote, pipe, backslash or non-printable character, instead of relying on every caller having validated them.
- AppleScript string escaping now also covers carriage returns, tabs and other control or line-separator characters.
- Notification sound names are restricted to plain file names, so a hand-edited config cannot make the plugin play
  an arbitrary file path.

## [1.5.0] - 2026-12-06

### Fixed
- Quotes in a subunit (London pence `GBp`/`GBX`, South African cents `ZAc`, Israeli agorot `ILA`) were treated as
  US dollars, so a share at 1250p showed as `$1,250.00`. Prices, the extended-hours price, the 52-week high, the
  period changes and dividends are now converted to pounds, rand or shekels. Alert levels for such tickers are
  entered in the main unit (e.g. 12.5 for 1250p). Cached yearly data of such tickers is corrected within 6 hours.

### Changed
- The portfolio total, its daily change and P/L now include positions priced in other currencies, converted to USD at
  the latest Yahoo exchange rate (refreshed hourly, last known rate kept if a refresh fails). Before, such positions
  were silently left out. While no rate is known the menu lists the positions that are not in the total.

## [1.4.3] - 2026-12-06

### Added
- Tests for the menu commands, dialogs, Yahoo request errors and number formatting; CI reports coverage and fails
  below 90% (now 94%).
- A log file, `~/.cache/swiftbar_prices.log` (private, rotated at 100 KB), with unexpected errors and tracebacks:
  unreadable or corrupt config/cache, failed saves, bad data from Yahoo, failed updates and crashes.
  `SWIFTBAR_PRICES_DEBUG=1` also logs routine failures (network, rate limits).

### Fixed
- Very small prices (SHIB, PEPE and the like) were shown as `$0.0000`; they now keep three significant digits.
- A NaN/Infinity or non-positive price in Yahoo's response (JSON allows `NaN`) is rejected as a data error instead
  of reaching the menu; NaN points in the yearly history are ignored.

### Changed
- Internal: the silent `except Exception: pass` blocks in storage, language detection and locking are narrowed to
  the errors they expect and log the rest.

## [1.4.2] - 2026-12-06

### Changed
- Internal: menu commands are separate registered functions instead of one long `if/elif` chain; the repeated
  "ask for a number" dialog logic is shared. A negative quantity or cost is now rejected instead of being set to 0.
- Internal: type hints and `TypedDict`s for the config, tickers and cached data; CI runs `mypy`.

## [1.4.1] - 2026-12-06

### Changed
- Internal: `render()` is split into small functions; the notification sound is passed in instead of re-reading the config.

## [1.4.0] - 2026-12-06

### Changed
- Prices and history are requested concurrently, so many tickers no longer add up their timeouts.
- Without a network the plugin no longer retries the second Yahoo host.
- Code is formatted with `ruff format` (CI checks it).

### Fixed
- Menu clicks and background refreshes no longer overwrite each other's changes to the config and cache
  (unique temp files, file lock, merge on save).
- A hand-edited config with wrong value types no longer breaks the menu; malformed menu commands are ignored.

## [1.3.0] - 2026-12-06

### Added
- The menu shows the plugin version and, when a newer release exists on GitHub, an "Update" button.
  Updates are installed only from releases signed with the maintainer's ed25519 key (verified with
  `ssh-keygen -Y verify`), never downgrade, and keep the previous version in `~/.cache`.

## [1.2.0] - 2026-12-06

### Added
- "Change ticker …" in each ticker's settings replaces a ticker in place.
- Per-ticker bar price format: thousands (`44.8k`), no cents (`44,767`) or with cents (`44,766.58`), stepped with ◀ / ▶ in the ticker's settings; "auto" keeps the previous behavior.

### Changed
- Newly added tickers are shown in the menu bar right away.

### Fixed
- Removing every ticker no longer brings back QQQI and BTC-USD; they are only the defaults of a first run.

## [1.1.1] - 2026-12-06

### Changed
- The language menu is always titled "🌐 Language" in every UI language, so it stays easy to find.

## [1.1.0] - 2026-12-06

### Added
- Serbian (Latin script) and Romanian localizations; selectable in Settings → Language and picked automatically when macOS is set to Serbian or Romanian.

## [1.0.2] - 2026-12-06

### Changed
- The 🟢/🔴 indicator is hidden while a stock's exchange is closed (the bar shows the bare ticker icon); it stays during pre-/post-market and for crypto.

## [1.0.1] - 2026-12-05

### Fixed
- The "Settings" menu item could be rendered disabled by SwiftBar; it now carries an explicit no-op action.
- English label for an unset average buy price.

## [1.0.0] - 2026-12-05

### Added
- Compact menu bar with per-ticker icons, optional 🟢/🔴 indicator and total portfolio value.
- Positions, average buy price, profit/loss, weekly/monthly/yearly change, distance from 52-week high.
- Dividend tracking (last payment, estimated next date, trailing yield, projected income).
- Notifications with selectable sound: daily moves, one-shot price levels, new dividends.
- Market state with pre/post-market price for stocks and ETFs.
- Per-ticker refresh intervals, failure back-off, offline indicator and cached fallback.
- Full settings UI in the dropdown menu, including adding and removing tickers.
- English and Russian interface (automatic by system language, selectable in settings).

### Security
- Owner-only (`0600`) config and cache files.
- HTTPS-only, size-capped `curl` requests; no shell invocation.
- Validation of tickers and sanitization of icons/currency codes in menu output and AppleScript.

[Unreleased]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.4.1...HEAD
[1.4.1]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/rQC2Qm7p7U/swiftbar-prices/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/rQC2Qm7p7U/swiftbar-prices/releases/tag/v1.0.0
