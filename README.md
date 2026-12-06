# SwiftBar Prices

[![CI](https://github.com/rQC2Qm7p7U/swiftbar-prices/actions/workflows/ci.yml/badge.svg)](https://github.com/rQC2Qm7p7U/swiftbar-prices/actions/workflows/ci.yml)
[![CodeQL](https://github.com/rQC2Qm7p7U/swiftbar-prices/actions/workflows/codeql.yml/badge.svg)](https://github.com/rQC2Qm7p7U/swiftbar-prices/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![macOS](https://img.shields.io/badge/macOS-SwiftBar-black)

Track stocks, ETFs and crypto from the macOS menu bar. A single-file
[SwiftBar](https://github.com/swiftbar/SwiftBar) plugin with a compact bar, portfolio value and P/L,
dividend tracking, price alerts with sound, and a full settings UI inside the dropdown menu.
No API keys, no dependencies beyond Python 3 and `curl`, no telemetry.

```
Menu bar:   🟢 Ⓠ 49.0   🔴 ₿ 42.7   Σ $15.6k

Dropdown:   Ⓠ QQQI   $49.00   ▼ 2.20%
            ↳ Position: 100 × $49.00 = $4,900.00  (−$110.00 today)
            ↳ P/L: −$150.00 (−3.0%) vs. average $50.50
            ↳ week +0.8%  ·  month +0.2%  ·  year −10.8%
            ↳ From 52-week high: −15.3% (high $57.84)
            ↳ Dividend: $0.58 (ex-date 18 Nov)  ·  next ≈ 19 Dec
            ↳ Last 12 months: $7.58/share, yield 15.5%  ·  ≈ $758.50/year on your position
            ↳ Market closed
            ⚙︎ Settings ▸
```

## Features

- **Compact menu bar** - an icon and a short price per ticker (`₿ 42.7` means $42,7xx), optional 🟢/🔴
  indicator and an optional total portfolio value (`Σ $15.6k`).
- **Portfolio** - quantity and average buy price per ticker; value, daily change and profit/loss per
  position and in total. Positions in other currencies (EUR, GBP, ...) are converted to USD in the total, and
  London pence, South African cents and Israeli agorot are shown in pounds, rand and shekels.
- **Market context** - 1-week / 1-month / 1-year change, distance from the 52-week high, and market
  state (open, pre-market, post-market, closed) with extended-hours price.
- **Dividends** - last payment, estimated next ex-date, trailing-12-month yield and projected annual
  income on your position; notification when a new dividend appears.
- **Notifications with sound** - large daily moves (configurable threshold), custom price levels
  (one-shot, direction detected automatically) and new dividends. Pick any macOS system sound.
- **Rate-limit friendly** - per-ticker refresh interval (default: crypto 1 min, stocks/ETFs 1 h),
  back-off after failures, cached data when the network is down (`~` marker, `⚠︎ no network`).
- **English, Russian, Serbian (Latin) and Romanian UI** - follows the macOS language by default, switchable in the settings.
- **Everything in the menu** - add/remove tickers, edit quantities, icons, intervals and alerts
  without touching a file, and export or import all settings to move to another Mac.

## Requirements

- macOS with [SwiftBar](https://github.com/swiftbar/SwiftBar) 2.x
- Python 3.9+ (the Xcode Command Line Tools' `/usr/bin/python3` works) and the system `curl`

## Installation

```sh
brew install --cask swiftbar
git clone https://github.com/rQC2Qm7p7U/swiftbar-prices.git
cd swiftbar-prices
./install.sh            # copies prices.1m.py into ~/SwiftBarPlugins
```

Open SwiftBar and choose `~/SwiftBarPlugins` as the plugin folder (or pass another folder to
`install.sh`). To start SwiftBar at login, enable *Launch at Login* in its preferences.

## Updating

**From v1.3.0 on** the plugin updates itself: the menu shows the version (⚙︎ Settings → *Version*), and when a
newer release is published, an **⬆ Update to vX.Y.Z …** item appears above *Settings*. Click it, confirm, and the
plugin file is replaced (the previous version is kept in `~/.cache/swiftbar_prices.previous.py`). Your settings
(`~/.config/swiftbar_prices.json`) are never touched. Updates are only installed if they carry a valid
signature of the maintainer's key, see [SECURITY.md](SECURITY.md).

**From an older version (before v1.3.0)** update once by hand; after that the button takes over.
Download `prices.1m.py` from the [latest release](https://github.com/rQC2Qm7p7U/swiftbar-prices/releases/latest),
put it into your SwiftBar plugin folder (default `~/SwiftBarPlugins`) replacing the old file, run
`chmod +x ~/SwiftBarPlugins/prices.1m.py` and choose *Refresh All* in SwiftBar.

To check the signature before installing (recommended), run this in Terminal; it installs the file only if the
signature is valid:

```sh
cd "$(mktemp -d)"
B=https://github.com/rQC2Qm7p7U/swiftbar-prices/releases/latest/download
curl -fsSLO $B/prices.1m.py && curl -fsSLO $B/prices.1m.py.sig
echo 'release namespaces="swiftbar-prices" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHLCyjKuBRVgpCcgVGB3ErHFweeKCNNGnKs/Q0nUc5cl' > signers
ssh-keygen -Y verify -f signers -I release -n swiftbar-prices -s prices.1m.py.sig < prices.1m.py \
  && install -m 755 prices.1m.py ~/SwiftBarPlugins/prices.1m.py
```

## Usage

Open the menu and go to **⚙︎ Settings**:

| Setting | What it does |
| --- | --- |
| Indicator style | 🟢/🔴 before the icon, instead of the icon, or off |
| Show total in bar | Toggles `Σ $…` (needs quantities) |
| Language | Auto (follows macOS), English, Русский, Srpski (latinica) or Română |
| Notifications | Daily-move alerts, threshold in %, new-dividend alerts |
| Notification sound | Any macOS system sound, or none |
| *Per ticker* | Quantity, average buy price, icon, show in bar, price-level alerts, refresh interval, remove |
| Add ticker | Any Yahoo Finance symbol, e.g. `ETH-USD`, `SPY`, `AAPL`, `^GSPC` |
| Export / import settings | Save all settings (tickers, positions, alerts) to a JSON file, or load them from one, e.g. on a new Mac |
| Refresh now | Bypasses the refresh intervals once |

**Price alerts.** Enter a full price such as `40000`. The plugin notes which side of the level the
current price is on and notifies once when the price reaches it from either direction, then
removes the level.

**Moving to another Mac.** *Export settings …* saves your settings to a file you choose (mode `0600`, since it
contains your holdings); *Import settings …* on the other Mac loads it. An import is validated like a hand-edited
config, asks for confirmation, replaces the current settings and keeps a copy of them in
`~/.cache/swiftbar_prices.config.previous.json`. Cached prices are not part of the export.

## Configuration

Settings live in `~/.config/swiftbar_prices.json` (created on first run, mode `0600`) and are
normally edited through the menu. Cached quotes are stored in `~/.cache/swiftbar_prices.json`.

```jsonc
{
  "tickers": [
    {"sym": "QQQI", "icon": "Ⓠ", "qty": 100, "cost": 50.5, "bar": true,
     "interval": null, "alerts": [{"dir": "above", "price": 55}]}
  ],
  "lang": "auto",          // "auto" | "en" | "ru" | "sr" | "ro"
  "bar_style": "dot",      // "dot" | "replace" | "off"
  "show_total": true,
  "alerts": true, "alert_pct": 5.0,
  "div_alerts": true,
  "sound": "Glass"         // any /System/Library/Sounds name, or null
}
```

The refresh rate of the plugin itself is set by the file name (`prices.1m.py` = every minute);
per-ticker intervals are applied on top of it.

## Troubleshooting

Unexpected problems (an unreadable config, a failed save, unexpected data from Yahoo, a crash, a failed update) are
written to `~/.cache/swiftbar_prices.log` (mode `0600`, rotated at 100 KB into `swiftbar_prices.log.1`). Expected
failures such as being offline or rate-limited are only logged when you run the plugin from a terminal with debugging on:

```sh
SWIFTBAR_PRICES_DEBUG=1 python3 prices.1m.py >/dev/null; tail ~/.cache/swiftbar_prices.log
```

Please attach the relevant log lines (they may name tickers, but never your quantities or buy prices) to bug reports.

## Privacy and security

- All data stays on your Mac. The plugin only talks to Yahoo Finance (prices) and GitHub (update check) over
  HTTPS (`curl`, HTTPS-only, capped response size) and sends no identifiers, quantities or other personal data.
- Config and cache files are created with owner-only permissions because they reveal your holdings.
- Subprocesses are invoked with argument lists (never through a shell); user-supplied tickers, icons
  and values are validated or sanitized before they reach the menu or AppleScript.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Limitations

- Quotes come from Yahoo Finance's **unofficial** chart endpoint, which is not covered by an SLA and
  may change or rate-limit requests. Prices can be delayed.
- The portfolio total is shown in USD. Positions quoted in another currency (e.g. EUR, GBP) are converted at the
  latest Yahoo exchange rate (`EURUSD=X`, refreshed hourly); until a rate is known the position is left out and the
  menu says so. The rates used are listed under the total (`1 EUR = $1.1000`). The average buy price of a ticker is in the ticker's own currency.
- Ex-dividend dates come from Yahoo; the "next" date is an estimate based on past frequency.

## Disclaimer

This software is provided for informational purposes only and is not financial advice. Data may be
delayed, incomplete or wrong. Use at your own risk. Not affiliated with Yahoo or Apple.

## Development

```sh
python3 -m unittest discover -s tests -v    # no third-party dependencies
pip install ruff mypy && ruff check . && ruff format --check . && mypy prices.1m.py
pip install coverage && coverage run -m unittest discover -s tests && coverage report
```

Contributions are welcome - see [CONTRIBUTING.md](CONTRIBUTING.md) and the
[changelog](CHANGELOG.md).

## License

[MIT](LICENSE)
