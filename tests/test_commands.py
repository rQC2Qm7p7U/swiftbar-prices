"""Tests for the menu commands, the dialog helpers, the Yahoo request error paths and number formatting edge cases."""

import fcntl
import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plugin import live_chart, load_plugin


def ticker(sym="QQQI", **kw):
    t = {"sym": sym, "icon": sym[0], "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []}
    t.update(kw)
    return t


class PluginCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.pm = load_plugin(self.home)
        self.pm._LANG = "en"

    def write_conf(self, tickers=None, **extra):
        conf = {"tickers": tickers if tickers is not None else [ticker("QQQI"), ticker("BTC-USD")], **extra}
        self.pm.save_json(self.pm.CONF, conf)

    def conf(self):
        return json.loads(Path(self.pm.CONF).read_text())

    def cache(self, **entries):
        self.pm.save_json(self.pm.CACHE, entries)


class CommandTests(PluginCase):
    """Menu commands run through handle() with the AppleScript dialogs mocked."""

    def run_cmd(self, *args, answer=None, confirmed=True):
        with (
            mock.patch.object(self.pm, "ask", return_value=answer) as ask,
            mock.patch.object(self.pm, "confirm", return_value=confirmed),
            mock.patch.object(self.pm, "message") as message,
            mock.patch.object(self.pm, "play_sound") as sound,
        ):
            self.pm.handle(list(args))
        self.ask, self.message, self.sound = ask, message, sound

    def test_toggles_and_choices(self):
        self.write_conf()
        for cmd, key in (
            ("toggle_total", "show_total"),
            ("toggle_alerts", "alerts"),
            ("toggle_div_alerts", "div_alerts"),
        ):
            self.assertTrue(self.conf().get(key, True))
            self.run_cmd(cmd)
            self.assertFalse(self.conf()[key])
        self.run_cmd("set_style", "replace")
        self.run_cmd("set_style", "bogus")
        self.assertEqual(self.conf()["bar_style"], "replace")
        self.run_cmd("set_sound", "Ping")
        self.assertEqual(self.conf()["sound"], "Ping")
        self.sound.assert_called_once_with("Ping")
        self.run_cmd("set_sound", "off")
        self.assertIsNone(self.conf()["sound"])
        self.run_cmd("toggle_bar", "QQQI")
        self.assertFalse(self.conf()["tickers"][0]["bar"])

    def test_set_qty_and_cost(self):
        self.write_conf()
        self.run_cmd("set_qty", "QQQI", answer="1 234,5")
        self.assertEqual(self.conf()["tickers"][0]["qty"], 1234.5)
        self.run_cmd("set_qty", "QQQI", answer="")  # empty = not held
        self.assertEqual(self.conf()["tickers"][0]["qty"], 0)
        self.run_cmd("set_cost", "QQQI", answer="$48.5")
        self.assertEqual(self.conf()["tickers"][0]["cost"], 48.5)
        self.message.assert_not_called()

    def test_invalid_numbers_are_rejected_with_a_message(self):
        self.write_conf([ticker(qty=5, cost=7)], alert_pct=5.0)
        for cmd, args, key, old in (
            ("set_qty", ("QQQI",), "qty", 5),
            ("set_cost", ("QQQI",), "cost", 7),
        ):
            for bad in ("abc", "-3"):
                self.run_cmd(cmd, *args, answer=bad)
                self.message.assert_called_once()
                self.assertEqual(self.conf()["tickers"][0][key], old)
        for bad in ("abc", "0", "-1", ""):
            self.run_cmd("set_alert_pct", answer=bad)
            self.assertEqual(self.conf()["alert_pct"], 5.0)
        self.run_cmd("set_alert_pct", answer="2,5")
        self.assertEqual(self.conf()["alert_pct"], 2.5)

    def test_cancelled_dialogs_change_nothing(self):
        self.write_conf([ticker(qty=5, cost=7)])
        for cmd in ("set_qty", "set_cost", "set_icon", "add_alert"):
            self.run_cmd(cmd, "QQQI", answer=None)
        self.run_cmd("set_alert_pct", answer=None)
        self.run_cmd("add", answer=None)
        t = self.conf()["tickers"][0]
        self.assertEqual((t["qty"], t["cost"], t["icon"], t["alerts"], len(self.conf()["tickers"])), (5, 7, "Q", [], 1))
        self.message.assert_not_called()

    def test_set_icon_is_sanitized(self):
        self.write_conf()
        self.run_cmd("set_icon", "QQQI", answer='A|"B')
        self.assertEqual(self.conf()["tickers"][0]["icon"], "AB")
        self.run_cmd("set_icon", "QQQI", answer='|"')  # nothing left after sanitizing
        self.assertEqual(self.conf()["tickers"][0]["icon"], "AB")

    def test_bar_format_steps_and_auto(self):
        self.write_conf()
        self.cache(
            **{
                "QQQI": {
                    "price": 49.0,
                    "prev": 49.0,
                    "pct": 0,
                    "kind": "stock",
                    "state": "closed",
                    "ext": None,
                    "cur": "USD",
                    "ts": 1,
                }
            }
        )
        self.run_cmd("bar_fmt", "QQQI", "1")  # auto is "int" for 49 -> next is "full"
        self.assertEqual(self.conf()["tickers"][0]["fmt"], "full")
        self.run_cmd("bar_fmt", "QQQI", "1")  # stays at the end
        self.assertEqual(self.conf()["tickers"][0]["fmt"], "full")
        self.run_cmd("bar_fmt", "QQQI", "-1")
        self.run_cmd("bar_fmt", "QQQI", "-1")
        self.assertEqual(self.conf()["tickers"][0]["fmt"], "k")
        self.run_cmd("bar_fmt", "QQQI", "auto")
        self.assertIsNone(self.conf()["tickers"][0]["fmt"])

    def test_add_alert_direction_comes_from_the_cached_price(self):
        self.write_conf()
        self.cache(
            **{
                "QQQI": {
                    "price": 49.0,
                    "prev": 49.0,
                    "pct": 0,
                    "kind": "stock",
                    "state": "closed",
                    "ext": None,
                    "cur": "USD",
                    "ts": 1,
                }
            }
        )
        self.run_cmd("add_alert", "QQQI", answer="55")
        self.run_cmd("add_alert", "QQQI", answer="40")
        self.run_cmd("add_alert", "BTC-USD", answer="60000")  # no cached price: direction is derived later
        self.assertEqual(
            self.conf()["tickers"][0]["alerts"], [{"dir": "above", "price": 55}, {"dir": "below", "price": 40}]
        )
        self.assertEqual(self.conf()["tickers"][1]["alerts"], [{"dir": None, "price": 60000}])
        self.run_cmd("add_alert", "QQQI", answer="-1")
        self.message.assert_called_once()
        self.assertEqual(len(self.conf()["tickers"][0]["alerts"]), 2)

    def test_remove_asks_for_confirmation(self):
        self.write_conf()
        self.run_cmd("remove", "QQQI", confirmed=False)
        self.assertEqual(len(self.conf()["tickers"]), 2)
        self.run_cmd("remove", "QQQI", confirmed=True)
        self.assertEqual([t["sym"] for t in self.conf()["tickers"]], ["BTC-USD"])

    def test_add_ticker(self):
        self.write_conf()
        entry = {
            "price": 1.0,
            "prev": 1.0,
            "pct": 0,
            "kind": "stock",
            "state": "closed",
            "ext": None,
            "cur": "USD",
            "ts": 1,
        }
        with mock.patch.object(self.pm, "fetch", return_value=entry) as fetch:
            self.run_cmd("add", answer=" spy ")
            fetch.assert_called_once_with("SPY")
        self.assertEqual([t["sym"] for t in self.conf()["tickers"]], ["QQQI", "BTC-USD", "SPY"])
        self.assertEqual(json.loads(Path(self.pm.CACHE).read_text())["SPY"], entry)  # shown without waiting a minute

    def test_add_ticker_rejects_bad_duplicate_and_unfetchable(self):
        self.write_conf()
        with mock.patch.object(self.pm, "fetch", side_effect=self.pm.FetchError("no")) as fetch:
            for answer in ("bad ticker!", "QQQI", "NOPE"):
                self.run_cmd("add", answer=answer)
                self.message.assert_called_once()
            fetch.assert_called_once_with("NOPE")  # invalid and duplicate tickers are not even requested
        self.assertEqual(len(self.conf()["tickers"]), 2)

    def test_change_ticker_keeps_position_settings(self):
        self.write_conf([ticker("QQQI", qty=3, bar=False, interval=900), ticker("BTC-USD")])
        entry = {
            "price": 1.0,
            "prev": 1.0,
            "pct": 0,
            "kind": "stock",
            "state": "closed",
            "ext": None,
            "cur": "USD",
            "ts": 1,
        }
        with mock.patch.object(self.pm, "fetch", return_value=entry):
            self.run_cmd("change", "QQQI", answer="QQQ")
            self.assertEqual(self.ask.call_args[0][1], "QQQI")  # the dialog starts with the current ticker
        first = self.conf()["tickers"][0]
        self.assertEqual((first["sym"], first["bar"], first["interval"]), ("QQQ", False, 900))
        self.assertEqual(first["qty"], 0)  # a different instrument: the old quantity does not carry over
        self.run_cmd("change", "QQQ", answer="QQQ")  # same ticker: no "already in the list" message
        self.message.assert_not_called()

    def test_update_command(self):
        self.write_conf()
        self.cache(_update={"tag": "v9.9.9"})
        with mock.patch.object(self.pm, "install_release") as install:
            self.run_cmd("update", confirmed=False)
            install.assert_not_called()
            self.run_cmd("update")
            install.assert_called_once_with("v9.9.9")
            self.message.assert_called_once()
        with mock.patch.object(self.pm, "install_release", side_effect=ValueError("bad signature")):
            self.run_cmd("update")
            self.message.assert_called_once()
        self.assertIn("update to v9.9.9 failed", Path(self.pm.LOG).read_text())
        self.assertEqual(len(self.conf()["tickers"]), 2)  # the config is not rewritten by "update"

    def test_refresh_now_expires_everything(self):
        self.write_conf()
        self.cache(
            QQQI={"price": 1, "ts": 12345},
            _hist={"QQQI": {"ts": 12345}},
            _fail={"QQQI": {"ts": 1}},
            _update={"tag": "v9.9.9", "ts": 5},
        )
        self.run_cmd("refresh_now")
        cache = json.loads(Path(self.pm.CACHE).read_text())
        self.assertEqual((cache["QQQI"]["ts"], cache["_hist"]["QQQI"]["ts"]), (0, 0))
        self.assertEqual(cache["_fail"], {})
        self.assertNotIn("_update", cache)

    def test_unknown_or_ticker_less_commands_are_harmless(self):
        self.write_conf()
        self.run_cmd("bogus")  # the first run fills in the default settings
        before = self.conf()
        for args in (["set_qty", "NOSUCH"], ["toggle_bar"], ["remove"], ["bogus", "x", "y"], ["set_style"]):
            self.run_cmd(*args)
        self.assertEqual(self.conf(), before)


class DialogTests(PluginCase):
    def test_esc(self):
        self.assertEqual(self.pm.esc('a"b\\c\nd'), 'a\\"b\\\\c\\nd')

    def test_ask_returns_text_or_none_when_cancelled(self):
        ok = subprocess.CompletedProcess([], 0, stdout=" 42 \n")
        with mock.patch.object(self.pm.subprocess, "run", return_value=ok) as run:
            self.assertEqual(self.pm.ask('say "x"', "7"), "42")
            script = run.call_args[0][0][2]
            self.assertIn('default answer "7"', script)
            self.assertIn('say \\"x\\"', script)  # quotes are escaped, not injected
        cancelled = subprocess.CompletedProcess([], 1, stdout="")
        with mock.patch.object(self.pm.subprocess, "run", return_value=cancelled):
            self.assertIsNone(self.pm.ask("x"))

    def test_confirm_and_message(self):
        with mock.patch.object(self.pm.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertTrue(self.pm.confirm("Sure?", "Go"))
            self.pm.message("Hi")
            self.assertEqual(run.call_count, 2)
        with mock.patch.object(self.pm.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            self.assertFalse(self.pm.confirm("Sure?", "Go"))

    def test_play_sound_only_for_existing_system_sounds(self):
        with mock.patch.object(self.pm.subprocess, "Popen") as popen:
            self.pm.play_sound(None)
            self.pm.play_sound("NoSuchSoundXYZ")
            popen.assert_not_called()
            with mock.patch.object(self.pm.os.path, "exists", return_value=True):
                self.pm.play_sound("Glass")
            self.assertEqual(popen.call_args[0][0], ["/usr/bin/afplay", "/System/Library/Sounds/Glass.aiff"])

    def test_system_language(self):
        for out, lang in (('(\n    "ru-RU",\n    "en-US"\n)', "ru"), ('(\n    "de-DE"\n)', "en"), ("garbage", "en")):
            self.pm._SYSTEM_LANG = None
            with mock.patch.object(
                self.pm.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=out)
            ):
                self.assertEqual(self.pm.system_lang(), lang)
        self.pm._SYSTEM_LANG = None
        with mock.patch.object(self.pm.subprocess, "run", side_effect=OSError("no defaults")):
            self.assertEqual(self.pm.system_lang(), "en")  # best effort: falls back to English


class RequestTests(PluginCase):
    """get_chart(): how each failure of curl or of the response is reported."""

    def curl_fails(self, code):
        return subprocess.CalledProcessError(code, "curl")

    def get(self, **kw):
        with mock.patch.object(self.pm.subprocess, "run", **kw) as run:
            try:
                return self.pm.get_chart("QQQI", "range=1d"), run
            except self.pm.FetchError as e:
                return e, run

    def test_success(self):
        chart = {"chart": {"result": [{"meta": {}}]}}
        res, run = self.get(return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(chart)))
        self.assertEqual(res, {"meta": {}})
        cmd = run.call_args[0][0]
        self.assertIn("--proto", cmd)
        self.assertIn("=https", cmd)
        self.assertTrue(cmd[-1].startswith("https://query1.finance.yahoo.com/v8/finance/chart/QQQI?"))

    def test_no_network_stops_after_the_first_host(self):
        for code in sorted(self.pm.NET_CODES):
            err, run = self.get(side_effect=self.curl_fails(code))
            self.assertTrue(err.net)
            self.assertEqual(run.call_count, 1)

    def test_timeout_is_a_network_error(self):
        err, run = self.get(side_effect=subprocess.TimeoutExpired("curl", 15))
        self.assertTrue(err.net)
        self.assertEqual(run.call_count, 1)

    def test_rate_limit_and_other_curl_errors_try_both_hosts(self):
        err, run = self.get(side_effect=self.curl_fails(22))
        self.assertFalse(err.net)
        self.assertIn("rate limit", str(err))
        self.assertEqual(run.call_count, 2)
        err, _ = self.get(side_effect=self.curl_fails(99))
        self.assertIn("99", str(err))

    def test_bad_responses_become_data_errors_and_are_logged(self):
        for body in ("not json", "{}", '{"chart": {"result": []}}', '{"chart": null}'):
            err, run = self.get(return_value=subprocess.CompletedProcess([], 0, stdout=body))
            self.assertIsInstance(err, self.pm.FetchError)
            self.assertFalse(err.net)
            self.assertEqual(run.call_count, 2)
        self.assertIn("unexpected data from Yahoo", Path(self.pm.LOG).read_text())

    def test_second_host_can_succeed_after_a_first_failure(self):
        chart = json.dumps({"chart": {"result": [{"ok": 1}]}})
        res, run = self.get(side_effect=[self.curl_fails(22), subprocess.CompletedProcess([], 0, stdout=chart)])
        self.assertEqual(res, {"ok": 1})
        self.assertEqual(run.call_count, 2)

    def test_curl_bytes_is_https_only_and_size_capped(self):
        with mock.patch.object(
            self.pm.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=b"x")
        ) as run:
            self.assertEqual(self.pm.curl_bytes("https://example.com/f", 123), b"x")
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--proto") + 1], "=https")
        self.assertEqual(cmd[cmd.index("--proto-redir") + 1], "=https")
        self.assertEqual(cmd[cmd.index("--max-filesize") + 1], "123")


class DataValidationTests(PluginCase):
    def fetch(self, price, prev=50.0):
        chart = live_chart(49.0, 50.0)
        chart["meta"]["regularMarketPrice"] = price  # bypass the helper's own arithmetic
        chart["meta"]["chartPreviousClose"] = prev
        with mock.patch.object(self.pm, "get_chart", return_value=chart):
            return self.pm.fetch("QQQI")

    def test_invalid_prices_are_rejected(self):
        for bad in (float("nan"), float("inf"), 0, -1, "49", None, True):
            with self.assertRaises(self.pm.FetchError, msg=repr(bad)):
                self.fetch(bad)
        with self.assertRaises(self.pm.FetchError):
            self.fetch(49.0, prev=float("nan"))

    def test_missing_previous_close_falls_back_to_the_price(self):
        e = self.fetch(49.0, prev=0)
        self.assertEqual((e["prev"], e["pct"]), (49.0, 0.0))

    def test_history_ignores_nan_and_missing_points(self):
        now = self.pm.time.time()
        stamps = [now - d * 86400 for d in (400, 40, 10, 2)]
        res = {
            "timestamp": stamps,
            "indicators": {
                "quote": [{"close": [100.0, float("nan"), None, 120.0], "high": [130.0, float("inf"), None, 125.0]}]
            },
        }
        with mock.patch.object(self.pm, "get_chart", return_value=res):
            h = self.pm.fetch_hist("QQQI")
        self.assertEqual(h["hi"], 130.0)
        self.assertEqual((h["w"], h["m"], h["y"]), (100.0, 100.0, 100.0))  # the only valid point is the old one

    def test_history_without_data(self):
        res = {"timestamp": [], "indicators": {"quote": [{"close": [], "high": []}]}}
        with mock.patch.object(self.pm, "get_chart", return_value=res):
            h = self.pm.fetch_hist("QQQI")
        self.assertEqual((h["w"], h["m"], h["y"], h["hi"], h["divs"]), (None, None, None, None, []))


class StorageEdgeTests(PluginCase):
    def test_load_conf_creates_defaults_when_missing_or_broken(self):
        conf = self.pm.load_conf()
        self.assertEqual([t["sym"] for t in conf["tickers"]], ["QQQI", "BTC-USD"])
        self.assertTrue(os.path.exists(self.pm.CONF))
        Path(self.pm.CONF).write_text("[1, 2]")  # valid JSON of the wrong shape
        self.assertEqual(len(self.pm.load_conf()["tickers"]), 2)

    def test_lock_times_out_instead_of_hanging(self):
        os.makedirs(os.path.dirname(self.pm.CACHE), exist_ok=True)
        holder = os.open(self.pm.CACHE + ".lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX)
        with self.pm.locked(timeout=0.2):
            pass  # reached without the lock
        self.assertIn("could not take the lock", Path(self.pm.LOG).read_text())

    def test_lock_failure_to_create_the_file_is_not_fatal(self):
        real_open = os.open

        def open_(path, *a, **k):
            if str(path).endswith(".lock"):
                raise OSError("read-only")
            return real_open(path, *a, **k)

        with mock.patch.object(self.pm.os, "open", side_effect=open_), self.pm.locked():
            pass
        self.assertIn("cannot create the lock file", Path(self.pm.LOG).read_text())


class FormatEdgeTests(PluginCase):
    def test_tiny_prices_keep_three_significant_digits(self):
        self.assertEqual(self.pm.fmt_price(0.0000123), "$0.0000123")
        self.assertEqual(self.pm.fmt_price(0.5), "$0.5000")
        self.assertEqual(self.pm.fmt_price(0.0123), "$0.0123")
        self.assertEqual(self.pm.fmt_bar_price(0.0000123), "0.0000123")
        self.assertEqual(self.pm.fmt_bar(0.0000123, "full"), "0.0000123")
        self.assertEqual(self.pm.fmt_bar(0.0000123, "int"), "0.0000123")
        self.assertEqual(self.pm.price_digits(1e-30), 10)  # capped
        self.assertEqual(self.pm.price_digits(0), 4)
        self.assertEqual(self.pm.price_digits(-1), 4)

    def test_large_and_zero_values_do_not_crash(self):
        for v in (0, 1e9, 1e15, 999.99, 9999.99):
            for f in (
                self.pm.fmt_bar_price,
                self.pm.fmt_price,
                self.pm.fmt_compact,
                self.pm.fmt_signed,
                self.pm.fmt_pct,
                self.pm.fmt_qty,
            ):
                self.assertIsInstance(f(v), str)
        self.assertEqual(self.pm.fmt_price(1e9), "$1,000,000,000.00")
        self.assertEqual(self.pm.fmt_pct(0), "+0.0%")
        self.assertEqual(self.pm.fmt_signed(-0.004), "−$0.00")

    def test_bar_modes(self):
        p = 44767.58
        self.assertEqual(
            [self.pm.fmt_bar(p, m) for m in (None, "k", "int", "full")], ["44.8", "44.8k", "44,768", "44,767.58"]
        )
        self.assertEqual(self.pm.fmt_bar(500, "k"), "500")  # "k" only applies from 1000
        self.assertEqual((self.pm.auto_mode(9999), self.pm.auto_mode(10000)), ("int", "k"))

    def test_parse_and_versions(self):
        self.assertEqual(self.pm.parse_num(" 1 234,5$ "), 1234.5)
        for bad in ("", "abc", "1.2.3"):
            with self.assertRaises(ValueError):
                self.pm.parse_num(bad)
        self.assertEqual(self.pm.version_tuple("v1.10.2"), (1, 10, 2))
        self.assertGreater(self.pm.version_tuple("v1.10.0"), self.pm.version_tuple("v1.9.9"))  # numeric, not textual
        for bad in ("1.2", "v1.2.3.4", "latest", "", None):
            self.assertIsNone(self.pm.version_tuple(bad))
        self.assertEqual(self.pm.interval_name(900), "15 min")
        self.assertEqual(self.pm.interval_name(1234), "1234 s")
        self.assertTrue(math.isfinite(self.pm.parse_num("1e3")))


if __name__ == "__main__":
    unittest.main()
