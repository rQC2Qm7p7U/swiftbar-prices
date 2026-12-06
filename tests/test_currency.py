"""Portfolio totals with positions priced in other currencies (converted to USD at the latest Yahoo rate)."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plugin import live_chart, load_plugin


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
        self.assertEqual(self.cache()["_fx"]["EUR"]["rate"], 1.10)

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


if __name__ == "__main__":
    unittest.main()
