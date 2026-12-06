"""Portfolio totals with positions priced in other currencies (converted to USD at the latest Yahoo rate)."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plugin import hist_chart, live_chart, load_plugin


def ticker(sym, qty=0, cost=0):
    return {"sym": sym, "icon": sym[0], "qty": qty, "cost": cost, "bar": True, "interval": None, "alerts": []}


class CurrencyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.pm = load_plugin(self._tmp.name)
        self.requests = []
        self.fx_rate = 1.10  # EURUSD=X; None = the request fails

        def chart(symbol, params):
            self.requests.append(symbol)
            if "range=1y" in params:
                raise self.pm.FetchError("no history in these tests")
            if symbol == "EURUSD=X":
                if self.fx_rate is None:
                    raise self.pm.FetchError("down")
                return live_chart(self.fx_rate, 1.0)
            if symbol == "SAP.DE":
                return live_chart(100.0, 98.0, currency="EUR")
            return live_chart(50.0, 50.0)

        for target, value in (
            ("get_chart", chart),
            ("fetch_latest_tag", lambda: None),
            ("notify", lambda *a: None),
            ("play_sound", lambda *a: None),
        ):
            patcher = mock.patch.object(self.pm, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_conf(self, tickers):
        self.pm.save_json(self.pm.CONF, {"tickers": tickers, "lang": "en", "alerts": False, "div_alerts": False})

    def render(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.pm.render()
        return buf.getvalue().splitlines()

    def cache(self):
        return json.loads(Path(self.pm.CACHE).read_text())

    def test_eur_position_is_converted_into_the_total(self):
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=10)])  # $500 + 10 x 100 EUR x 1.10
        lines = self.render()
        self.assertIn("Σ $1.6k", lines[0])
        text = "\n".join(lines)
        self.assertIn("Σ Total: $1,600.00", text)
        self.assertIn("€100.00", text)  # the ticker itself is still shown in its own currency
        self.assertNotIn("no exchange rate", text)
        self.assertIn("↳ Converted to USD at: 1 EUR = $1.1000", text)
        self.assertEqual(self.cache()["_fx"]["EUR"]["rate"], 1.10)

    def test_the_rate_line_lists_only_currencies_that_are_in_the_total(self):
        self.write_conf([ticker("QQQI", qty=10)])
        self.assertNotIn("Converted", "\n".join(self.render()))  # USD only: nothing was converted
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=0)])  # EUR ticker without a position
        self.assertNotIn("Converted", "\n".join(self.render()))
        self.fx_rate = None
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=10)])  # position left out: no rate to show
        text = "\n".join(self.render())
        self.assertNotIn("Converted", text)
        self.assertIn("no exchange rate yet", text)

    def test_the_rate_line_lists_every_currency_sorted(self):
        def chart(symbol, params):
            if "range=1y" in params:
                raise self.pm.FetchError("no history")
            rates = {"EURUSD=X": 1.1, "GBPUSD=X": 1.25}
            if symbol in rates:
                return live_chart(rates[symbol], 1.0)
            return (
                live_chart(1000.0, 1000.0, currency="GBp")
                if symbol == "VOD.L"
                else live_chart(100.0, 98.0, currency="EUR")
            )

        self.write_conf([ticker("VOD.L", qty=1), ticker("SAP.DE", qty=1)])
        with mock.patch.object(self.pm, "get_chart", side_effect=chart):
            text = "\n".join(self.render())
        self.assertIn("↳ Converted to USD at: 1 EUR = $1.1000, 1 GBP = $1.2500", text)

    def test_day_change_and_profit_use_the_rate_too(self):
        self.write_conf([ticker("SAP.DE", qty=10, cost=90)])
        text = "\n".join(self.render())
        self.assertIn("Σ Total: $1,100.00   +$22.00 (+2.04%) today", text)  # (100 - 98) x 10 x 1.10
        self.assertIn("Σ P/L: +$110.00 (+11.1%)", text)  # (100 - 90) x 10 x 1.10 on a basis of $990

    def test_rate_is_requested_only_when_needed_and_once_an_hour(self):
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=0)])  # no EUR position held
        self.render()
        self.assertNotIn("EURUSD=X", self.requests)
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=10)])
        self.render()
        self.render()
        self.assertEqual(self.requests.count("EURUSD=X"), 1)
        cache = self.cache()
        cache["_fx"]["EUR"]["ts"] -= self.pm.FX_EVERY
        self.pm.save_json(self.pm.CACHE, cache)
        self.fx_rate = 1.20
        self.render()
        self.assertEqual(self.requests.count("EURUSD=X"), 2)
        self.assertEqual(self.cache()["_fx"]["EUR"]["rate"], 1.20)

    def test_unknown_rate_leaves_the_position_out_and_says_so(self):
        self.fx_rate = None
        self.write_conf([ticker("QQQI", qty=10), ticker("SAP.DE", qty=10)])
        text = "\n".join(self.render())
        self.assertIn("Σ Total: $500.00", text)
        self.assertIn("Not in the total, no exchange rate yet: SAP.DE", text)

    def test_only_foreign_positions_and_no_rate_still_shows_the_note(self):
        self.fx_rate = None
        self.write_conf([ticker("SAP.DE", qty=10)])
        lines = self.render()
        self.assertNotIn("Σ", lines[0])
        self.assertIn("Not in the total, no exchange rate yet: SAP.DE", "\n".join(lines))

    def test_last_known_rate_is_kept_when_a_refresh_fails(self):
        self.write_conf([ticker("SAP.DE", qty=10)])
        self.render()
        cache = self.cache()
        cache["_fx"]["EUR"]["ts"] -= self.pm.FX_EVERY
        self.pm.save_json(self.pm.CACHE, cache)
        self.fx_rate = None
        text = "\n".join(self.render())
        self.assertIn("Σ Total: $1,100.00", text)  # the old rate still applies
        self.assertNotIn("no exchange rate", text)
        self.assertIn("fail", self.cache()["_fx"]["EUR"])
        before = self.requests.count("EURUSD=X")
        self.render()
        self.assertEqual(self.requests.count("EURUSD=X"), before)  # backs off after the failure

    def test_settings_and_dialogs_use_the_currency_of_the_ticker(self):
        t = ticker("SAP.DE", qty=10, cost=90)
        t["alerts"] = [{"dir": "above", "price": 120}]
        self.write_conf([t])
        text = "\n".join(self.render())
        self.assertIn("Average buy price: €90.00", text)
        self.assertIn("Remove level €120.00", text)
        self.assertNotIn("$90.00", text)
        with mock.patch.object(self.pm, "ask", return_value=None) as ask:
            self.pm.handle(["set_cost", "SAP.DE"])
        self.assertIn("Average buy price of SAP.DE, EUR", ask.call_args[0][0])

    def test_refresh_now_expires_the_rates(self):
        self.write_conf([ticker("SAP.DE", qty=10)])
        self.render()
        self.pm.handle(["refresh_now"])
        self.assertEqual(self.cache()["_fx"]["EUR"]["ts"], 0)

    def test_usd_rate_ignores_garbage_in_the_cache(self):
        self.write_conf([ticker("SAP.DE", qty=10)])
        run = self.pm.Run()
        self.assertEqual(run.usd_rate("USD"), 1.0)
        self.assertIsNone(run.usd_rate("EUR"))
        for bad in ({"rate": "1.1"}, {"rate": 0}, {"rate": float("nan")}, {"rate": -1}, {}, None):
            run.fx["EUR"] = bad
            self.assertIsNone(run.usd_rate("EUR"), msg=repr(bad))


class SubunitTests(unittest.TestCase):
    """London quotes are in pence (GBp), Johannesburg in cents (ZAc), Tel Aviv in agorot (ILA): 100 per main unit."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.pm = load_plugin(self._tmp.name)

    def fetch(self, currency):
        with mock.patch.object(self.pm, "get_chart", return_value=live_chart(1250.0, 1200.0, currency=currency)):
            return self.pm.fetch("VOD.L")

    def test_subunit_prices_are_converted_to_the_main_currency(self):
        for raw, cur in (("GBp", "GBP"), ("GBX", "GBP"), ("ZAc", "ZAR"), ("ILA", "ILS")):
            e = self.fetch(raw)
            self.assertEqual((e["cur"], e["price"], e["prev"]), (cur, 12.5, 12.0), msg=raw)
            self.assertAlmostEqual(e["pct"], 50 / 1200 * 100)  # the daily change does not depend on the unit

    def test_main_currencies_are_untouched(self):
        for raw, cur in (("USD", "USD"), ("EUR", "EUR"), ("GBP", "GBP"), (None, "USD"), ("???", "USD")):
            e = self.fetch(raw)
            self.assertEqual((e["cur"], e["price"]), (cur, 1250.0), msg=raw)

    def test_extended_hours_price_is_converted_too(self):
        chart = live_chart(1250.0, 1200.0, currency="GBp", state="post")
        chart["indicators"]["quote"][0]["close"] = [1240.0, 1260.0]
        with mock.patch.object(self.pm, "get_chart", return_value=chart):
            self.assertEqual(self.pm.fetch("VOD.L")["ext"], 12.6)

    def test_history_is_converted_with_the_price(self):
        res = hist_chart()
        res["meta"] = {"currency": "GBp"}
        with mock.patch.object(self.pm, "get_chart", return_value=res):
            h = self.pm.fetch_hist("VOD.L")
        self.assertEqual((h["w"], h["m"], h["y"], h["hi"]), (1.0, 1.0, 1.0, 1.2))
        self.assertEqual({d[1] for d in h["divs"]}, {0.005})
        with mock.patch.object(self.pm, "get_chart", return_value=hist_chart()):  # no meta: unchanged
            self.assertEqual(self.pm.fetch_hist("X")["hi"], 120.0)

    def test_pence_position_counts_in_the_total_in_pounds(self):
        def chart(symbol, params):
            if "range=1y" in params:
                raise self.pm.FetchError("no history")
            return live_chart(1.25, 1.2) if symbol == "GBPUSD=X" else live_chart(1000.0, 1000.0, currency="GBp")

        self.pm.save_json(self.pm.CONF, {"tickers": [ticker("VOD.L", qty=10)], "lang": "en", "alerts": False})
        buf = io.StringIO()
        with (
            mock.patch.object(self.pm, "get_chart", side_effect=chart),
            mock.patch.object(self.pm, "fetch_latest_tag", return_value=None),
            contextlib.redirect_stdout(buf),
        ):
            self.pm.render()
        text = buf.getvalue()
        self.assertIn("Σ Total: $125.00", text)  # 10 x 1000p = GBP 100 = USD 125
        self.assertIn("£10.00", text)


if __name__ == "__main__":
    unittest.main()
