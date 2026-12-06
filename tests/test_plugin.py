"""Unit tests for the SwiftBar plugin. The network, notifications and sounds are mocked."""
import contextlib
import importlib.util
import io
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent / "prices.1m.py"


def load_plugin(home):
    """Import the plugin with HOME pointing at a temp dir (paths are computed at import time)."""
    with mock.patch.dict(os.environ, {"HOME": home}):
        spec = importlib.util.spec_from_file_location("prices_plugin", PLUGIN)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def live_chart(price, prev, instrument="ETF", currency="USD", state="closed"):
    now = time.time()
    far = {"start": now - 9e5, "end": now - 8e5}
    periods = {"pre": dict(far), "regular": dict(far), "post": dict(far)}
    if state in ("pre", "open", "post"):
        periods["regular" if state == "open" else state] = {"start": now - 100, "end": now + 100}
    return {
        "meta": {"regularMarketPrice": price, "chartPreviousClose": prev, "instrumentType": instrument,
                 "currency": currency, "currentTradingPeriod": periods},
        "indicators": {"quote": [{"close": [price - 0.5, None]}]},
    }


def hist_chart():
    now = time.time()
    stamps = [now - (370 - i) * 86400 for i in range(370)]
    closes = [100.0] * 370
    highs = [100.0] * 370
    highs[100] = 120.0
    divs = {str(i): {"amount": 0.5, "date": now - (i * 30 + 5) * 86400} for i in range(12)}
    return {"timestamp": stamps, "indicators": {"quote": [{"close": closes, "high": highs}]},
            "events": {"dividends": divs}}


class FormattingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.pm = load_plugin(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_bar_price(self):
        f = self.pm.fmt_bar_price
        self.assertEqual(f(42938.4), "42.9")
        self.assertEqual(f(5432.1), "5,432")
        self.assertEqual(f(49.0), "49.0")
        self.assertEqual(f(0.5), "0.5000")

    def test_compact_and_signed(self):
        self.assertEqual(self.pm.fmt_compact(15610), "$15.6k")
        self.assertEqual(self.pm.fmt_compact(850), "$850")
        self.assertEqual(self.pm.fmt_compact(2_500_000), "$2.50M")
        self.assertEqual(self.pm.fmt_signed(-110), "−$110.00")
        self.assertEqual(self.pm.fmt_pct(3.04), "+3.0%")

    def test_parse_num(self):
        self.assertEqual(self.pm.parse_num("40 000"), 40000)
        self.assertEqual(self.pm.parse_num("$48,5"), 48.5)
        with self.assertRaises(ValueError):
            self.pm.parse_num("abc")

    def test_symbol_validation(self):
        ok = ["QQQI", "BTC-USD", "^GSPC", "BRK.B", "EURUSD=X"]
        bad = ["a b", "X|Y", 'X"Y', "A" * 21, ""]
        self.assertTrue(all(self.pm.SYMBOL_RE.match(s) for s in ok))
        self.assertFalse(any(self.pm.SYMBOL_RE.match(s) for s in bad))

    def test_sanitizers(self):
        cleaned = self.pm.clean_text('Q | bash="/bin/sh"\n')
        self.assertNotIn("|", cleaned)
        self.assertNotIn('"', cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertEqual(self.pm.clean_currency("EUR"), "EUR")
        self.assertEqual(self.pm.clean_currency("USD | bash=x"), "USD")
        self.assertEqual(self.pm.clean_currency(None), "USD")

    def test_applescript_escape(self):
        self.assertEqual(self.pm.esc('a"b\\c\nd'), 'a\\"b\\\\c\\nd')

    def test_default_intervals(self):
        self.assertEqual(self.pm.effective_interval({}, {"kind": "crypto"}), 60)
        self.assertEqual(self.pm.effective_interval({}, {"kind": "stock"}), 3600)
        self.assertEqual(self.pm.effective_interval({"interval": 300}, {"kind": "stock"}), 300)


class FetchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.pm = load_plugin(self._tmp.name)

    def test_stock_closed(self):
        with mock.patch.object(self.pm, "get_chart", return_value=live_chart(49.0, 50.1)):
            e = self.pm.fetch("QQQI")
        self.assertEqual(e["kind"], "stock")
        self.assertEqual(e["state"], "closed")
        self.assertAlmostEqual(e["pct"], -2.195, places=2)

    def test_stock_post_market_has_extended_price(self):
        with mock.patch.object(self.pm, "get_chart", return_value=live_chart(49.0, 50.1, state="post")):
            e = self.pm.fetch("QQQI")
        self.assertEqual(e["state"], "post")
        self.assertEqual(e["ext"], 48.5)

    def test_crypto_trades_around_the_clock(self):
        chart = live_chart(42938.0, 45419.0, instrument="CRYPTOCURRENCY")
        with mock.patch.object(self.pm, "get_chart", return_value=chart):
            e = self.pm.fetch("BTC-USD")
        self.assertEqual((e["kind"], e["state"]), ("crypto", "24/7"))

    def test_malformed_response_raises_fetch_error(self):
        with mock.patch.object(self.pm, "get_chart", return_value={"meta": {}}):
            with self.assertRaises(self.pm.FetchError):
                self.pm.fetch("QQQI")

    def test_history(self):
        with mock.patch.object(self.pm, "get_chart", return_value=hist_chart()):
            h = self.pm.fetch_hist("QQQI")
        self.assertEqual(h["hi"], 120.0)
        self.assertEqual(len(h["divs"]), 12)
        self.assertEqual(h["divs"], sorted(h["divs"]))
        self.assertTrue(all(h[k] is not None for k in ("w", "m", "y")))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.pm = load_plugin(self.home)
        self.notes = []
        for name, value in (("notify", lambda *a: self.notes.append(a)), ("play_sound", lambda *a: None)):
            patcher = mock.patch.object(self.pm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        def fake_chart(symbol, params):
            if "range=1y" in params:
                return hist_chart()
            if symbol == "BTC-USD":
                return live_chart(42938.0, 45419.0, instrument="CRYPTOCURRENCY")
            return live_chart(49.0, 50.1)

        patcher = mock.patch.object(self.pm, "get_chart", side_effect=fake_chart)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_conf(self, **overrides):
        conf = {
            "tickers": [
                {"sym": "QQQI", "icon": "Ⓠ", "qty": 100, "cost": 50.5, "bar": True, "interval": None, "alerts": []},
                {"sym": "BTC-USD", "icon": "₿", "qty": 0.25, "cost": 30000, "bar": True, "interval": None,
                 "alerts": []},
            ],
            "lang": "en", "bar_style": "dot", "show_total": True, "alerts": False, "alert_pct": 5.0,
            "div_alerts": False, "sound": None,
        }
        conf.update(overrides)
        Path(self.pm.CONF).parent.mkdir(parents=True, exist_ok=True)
        Path(self.pm.CONF).write_text(json.dumps(conf))

    def render(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.pm.render()
        return buf.getvalue().splitlines()

    def test_bar_line_and_menu(self):
        self.write_conf()
        lines = self.render()
        self.assertEqual(lines[0], "Ⓠ 49.0   🔴 ₿ 42.9   Σ $15.6k")
        text = "\n".join(lines)
        self.assertIn("P/L", text)
        self.assertIn("Dividend", text)
        self.assertIn("⚙︎ Settings", text)

    def test_indicator_styles(self):
        self.write_conf(bar_style="replace", show_total=False)
        self.assertEqual(self.render()[0], "Ⓠ 49.0   🔴 42.9")
        self.write_conf(bar_style="off", show_total=False)
        Path(self.pm.CACHE).unlink()
        self.assertEqual(self.render()[0], "Ⓠ 49.0   ₿ 42.9")

    def test_no_dot_when_market_closed_but_dot_in_extended_hours(self):
        self.write_conf(show_total=False)
        self.assertEqual(self.render()[0], "Ⓠ 49.0   🔴 ₿ 42.9")  # closed stock: bare icon
        self.write_conf(show_total=False, bar_style="replace")
        Path(self.pm.CACHE).unlink()
        self.assertEqual(self.render()[0], "Ⓠ 49.0   🔴 42.9")
        for state in ("pre", "post", "open"):
            with mock.patch.object(self.pm, "get_chart", side_effect=lambda s, p, st=state: (
                    hist_chart() if "range=1y" in p else live_chart(49.0, 50.1, state=st))):
                self.write_conf(show_total=False)
                Path(self.pm.CACHE).unlink(missing_ok=True)
                self.assertTrue(self.render()[0].startswith("🔴 Ⓠ 49.0"), state)

    def test_price_level_alert_fires_once_and_is_removed(self):
        self.write_conf()
        conf = json.loads(Path(self.pm.CONF).read_text())
        conf["tickers"][0]["alerts"] = [{"dir": "above", "price": 45}, {"dir": "above", "price": 99}]
        Path(self.pm.CONF).write_text(json.dumps(conf))
        self.render()
        self.assertEqual(len(self.notes), 1)
        left = json.loads(Path(self.pm.CONF).read_text())["tickers"][0]["alerts"]
        self.assertEqual(left, [{"dir": "above", "price": 99}])

    def test_alert_direction_resolved_from_current_price(self):
        self.write_conf()
        conf = json.loads(Path(self.pm.CONF).read_text())
        conf["tickers"][0]["alerts"] = [{"dir": None, "price": 60}]
        Path(self.pm.CONF).write_text(json.dumps(conf))
        self.render()
        left = json.loads(Path(self.pm.CONF).read_text())["tickers"][0]["alerts"]
        self.assertEqual(left, [{"dir": "above", "price": 60}])
        self.assertEqual(self.notes, [])

    def test_daily_move_alert_once_per_day(self):
        self.write_conf(alerts=True, alert_pct=5.0)
        self.render()  # BTC is -5.5% -> one notification
        self.assertEqual(len(self.notes), 1)
        Path(self.pm.CACHE).write_text(json.dumps(
            {"_alerts": json.loads(Path(self.pm.CACHE).read_text())["_alerts"]}))
        self.render()
        self.assertEqual(len(self.notes), 1)

    def test_offline_shows_warning_marker(self):
        self.write_conf(show_total=False)
        self.render()
        cache = json.loads(Path(self.pm.CACHE).read_text())
        for sym in ("QQQI", "BTC-USD"):
            cache[sym]["ts"] = time.time() - 4 * 3600
        Path(self.pm.CACHE).write_text(json.dumps(cache))
        with mock.patch.object(self.pm, "get_chart", side_effect=self.pm.FetchError("no network", True)):
            self.assertEqual(self.render()[0], "⚠︎ no network")

    def test_russian_ui(self):
        self.write_conf(lang="ru")
        text = "\n".join(self.render())
        self.assertIn("⚙︎ Настройки", text)
        self.assertIn("Прибыль", text)
        self.assertIn("Дивиденд", text)

    def test_serbian_latin_ui(self):
        self.write_conf(lang="sr")
        text = "\n".join(self.render())
        self.assertIn("⚙︎ Podešavanja", text)
        self.assertIn("Dobit/gubitak", text)
        self.assertIn("Dividenda", text)
        self.assertIn("Srpski (latinica)", text)

    def test_romanian_ui(self):
        self.write_conf(lang="ro")
        text = "\n".join(self.render())
        self.assertIn("⚙︎ Setări", text)
        self.assertIn("Profit/pierdere", text)
        self.assertIn("Dividend", text)
        self.assertIn("Română", text)

    def test_language_menu_title_is_always_english(self):
        for lang in ("en", "ru", "sr", "ro"):
            self.write_conf(lang=lang)
            self.assertIn("--🌐 Language", self.render(), lang)

    def test_translations_cover_the_same_keys(self):
        for table in (self.pm.SR, self.pm.RO):
            self.assertEqual(set(table), set(self.pm.RU))

    def test_language_setting_persists(self):
        self.write_conf()
        self.pm.handle(["set_lang", "ru"])
        self.assertEqual(json.loads(Path(self.pm.CONF).read_text())["lang"], "ru")
        self.pm.handle(["set_lang", "sr"])
        self.assertEqual(json.loads(Path(self.pm.CONF).read_text())["lang"], "sr")
        self.pm.handle(["set_lang", "ro"])
        self.assertEqual(json.loads(Path(self.pm.CONF).read_text())["lang"], "ro")
        self.pm.handle(["set_lang", "bogus"])  # invalid values are ignored
        self.assertEqual(json.loads(Path(self.pm.CONF).read_text())["lang"], "ro")

    def test_private_file_permissions(self):
        self.write_conf()
        self.render()
        mode = stat.S_IMODE(os.stat(self.pm.CACHE).st_mode)
        self.assertEqual(mode, 0o600)

    def test_malicious_ticker_and_icon_are_dropped_or_cleaned(self):
        self.write_conf()
        conf = json.loads(Path(self.pm.CONF).read_text())
        conf["tickers"].append({"sym": 'EVIL" bash=/bin/sh', "icon": "x", "qty": 0, "cost": 0, "bar": True,
                                "interval": None, "alerts": []})
        conf["tickers"][0]["icon"] = 'Ⓠ | bash="/bin/sh" terminal=true'
        Path(self.pm.CONF).write_text(json.dumps(conf))
        text = "\n".join(self.render())
        self.assertNotIn("EVIL", text)
        self.assertNotIn("/bin/sh", text)


if __name__ == "__main__":
    unittest.main()
