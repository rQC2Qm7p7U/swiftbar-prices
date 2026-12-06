"""Export and import of the settings file from the menu."""

import contextlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plugin import live_chart, load_plugin


def ticker(sym, **kw):
    t = {"sym": sym, "icon": sym[0], "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []}
    t.update(kw)
    return t


class TransferCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.out = os.path.join(self.home, "elsewhere")
        os.makedirs(self.out)
        self.pm = load_plugin(self.home)
        self.pm._LANG = "en"
        self.mine = {
            "tickers": [ticker("QQQI", qty=100, cost=50.5, alerts=[{"dir": "above", "price": 55}]), ticker("BTC-USD")],
            "lang": "en",
            "alert_pct": 3.5,
            "sound": "Ping",
        }
        self.pm.save_json(self.pm.CONF, self.mine)

    def run_cmd(self, cmd, path=None, confirmed=True):
        with (
            mock.patch.object(self.pm, "choose_file", return_value=path) as choose,
            mock.patch.object(self.pm, "confirm", return_value=confirmed) as confirm,
            mock.patch.object(self.pm, "message") as message,
        ):
            self.pm.handle([cmd])
        self.choose, self.confirm, self.message = choose, confirm, message

    def conf(self):
        return json.loads(Path(self.pm.CONF).read_text())

    def write(self, name, content):
        path = os.path.join(self.out, name)
        Path(path).write_text(content if isinstance(content, str) else json.dumps(content))
        return path


class ExportTests(TransferCase):
    def test_export_writes_the_settings_privately_and_adds_the_extension(self):
        self.run_cmd("export_conf", os.path.join(self.out, "backup"))
        path = os.path.join(self.out, "backup.json")
        exported = json.loads(Path(path).read_text())
        self.assertEqual(exported, self.pm.load_conf())
        self.assertEqual(exported["tickers"][0]["qty"], 100)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)  # it reveals the holdings
        self.assertEqual(sorted(os.listdir(self.out)), ["backup.json"])  # no temp files left
        self.assertIn("backup.json", self.message.call_args[0][0])
        self.assertEqual(self.choose.call_args[1]["save_as"], self.pm.EXPORT_NAME)

    def test_export_overwrites_an_existing_file_the_user_picked(self):
        path = self.write("s.json", "old")
        self.run_cmd("export_conf", path)
        self.assertEqual(json.loads(Path(path).read_text())["alert_pct"], 3.5)

    def test_cancelled_export_does_nothing(self):
        self.run_cmd("export_conf", None)
        self.assertEqual(os.listdir(self.out), [])
        self.message.assert_not_called()

    def test_unwritable_target_shows_a_message(self):
        self.run_cmd("export_conf", os.path.join(self.out, "no", "such", "\0dir", "x.json"))
        self.message.assert_called_once()
        self.assertIn("Could not write", self.message.call_args[0][0])
        self.assertEqual(self.conf()["alert_pct"], 3.5)  # the settings themselves are untouched


class ImportTests(TransferCase):
    def other(self):
        return {"tickers": [ticker("SPY", qty=2)], "lang": "ru", "alert_pct": 8, "sound": None, "show_total": False}

    def test_import_replaces_the_settings_and_keeps_a_copy(self):
        self.run_cmd("import_conf", self.write("o.json", self.other()))
        conf = self.conf()
        self.assertEqual([t["sym"] for t in conf["tickers"]], ["SPY"])
        self.assertEqual((conf["lang"], conf["alert_pct"], conf["sound"], conf["show_total"]), ("ru", 8, None, False))
        backup = json.loads(Path(self.pm.CONF_BACKUP).read_text())
        self.assertEqual([t["sym"] for t in backup["tickers"]], ["QQQI", "BTC-USD"])
        self.assertEqual(stat.S_IMODE(os.stat(self.pm.CONF_BACKUP).st_mode), 0o600)
        question = self.confirm.call_args[0][0]
        self.assertIn("1 tickers", question)
        self.assertIn("o.json", question)
        self.assertIn("1 tickers", self.message.call_args[0][0])

    def test_export_then_import_restores_everything(self):
        path = os.path.join(self.out, "b.json")
        self.run_cmd("export_conf", path)
        self.pm.save_json(self.pm.CONF, self.other())
        self.run_cmd("import_conf", path)
        self.assertEqual(self.conf(), self.pm.load_conf())
        self.assertEqual(self.conf()["tickers"][0], self.mine["tickers"][0])
        self.assertEqual(self.conf()["alert_pct"], 3.5)

    def test_declining_the_confirmation_changes_nothing(self):
        before = self.conf()
        self.run_cmd("import_conf", self.write("o.json", self.other()), confirmed=False)
        self.assertEqual(self.conf(), before)
        self.assertFalse(os.path.exists(self.pm.CONF_BACKUP))
        self.message.assert_not_called()

    def test_cancelled_import_does_nothing(self):
        before = self.conf()
        self.run_cmd("import_conf", None)
        self.assertEqual(self.conf(), before)
        self.confirm.assert_not_called()

    def test_files_that_are_not_settings_are_refused(self):
        before = self.conf()
        big = '{"tickers": [], "pad": "' + "x" * (self.pm.IMPORT_MAX + 1) + '"}'
        bad_files = {
            "not_json.json": "{nope",
            "list.json": "[1, 2]",
            "no_tickers.json": {"lang": "en"},
            "tickers_not_a_list.json": {"tickers": "QQQI"},
            "empty.json": {"tickers": []},
            "all_invalid.json": {"tickers": [{"sym": "bad sym!"}, 5, None, {"icon": "x"}]},
            "big.json": big,
            "binary.json": "\x00\x01",
        }
        for name, content in bad_files.items():
            self.run_cmd("import_conf", self.write(name, content))
            self.message.assert_called_once()
            self.assertIn("no valid settings", self.message.call_args[0][0], msg=name)
            self.confirm.assert_not_called()
            self.assertEqual(self.conf(), before, msg=name)
        self.run_cmd("import_conf", os.path.join(self.out, "missing.json"))
        self.assertIn("no valid settings", self.message.call_args[0][0])

    def test_imported_values_are_sanitized_like_a_hand_edited_config(self):
        hostile = {
            "tickers": [
                ticker('A" bash="x'),
                ticker(
                    "SPY", qty=-5, cost="lots", icon='I|"x', alerts=[{"dir": "sideways", "price": 5}, {"price": -1}]
                ),
            ],
            "lang": "klingon",
            "sound": "../../etc/passwd",
            "alert_pct": float("nan"),
            "bar_style": "disco",
        }
        self.run_cmd("import_conf", self.write("h.json", json.dumps(hostile)))
        conf = self.conf()
        self.assertEqual([t["sym"] for t in conf["tickers"]], ["SPY"])
        t = conf["tickers"][0]
        self.assertEqual((t["qty"], t["cost"], t["icon"], t["alerts"]), (0, 0, "Ix", [{"dir": None, "price": 5}]))
        self.assertEqual(
            (conf["lang"], conf["sound"], conf["alert_pct"], conf["bar_style"]),
            ("auto", "Glass", 5.0, "dot"),
        )

    def test_imported_tickers_show_up_in_the_menu(self):
        self.run_cmd("import_conf", self.write("o.json", self.other()))
        buf = io.StringIO()
        with (
            mock.patch.object(self.pm, "get_chart", return_value=live_chart(49.0, 50.0)),
            mock.patch.object(self.pm, "fetch_latest_tag", return_value=None),
            contextlib.redirect_stdout(buf),
        ):
            self.pm.render()
        text = buf.getvalue()
        self.assertIn("SPY", text)
        self.assertNotIn("QQQI", text)
        self.assertIn("Экспорт настроек …", text)  # the imported language applies right away
        self.assertIn("Импорт настроек …", text)


class ChooseFileTests(TransferCase):
    def script(self, **kw):
        done = subprocess.CompletedProcess([], 0, stdout="/Users/me/x y.json\n")
        with mock.patch.object(self.pm.subprocess, "run", return_value=done) as run:
            result = self.pm.choose_file('Pick "one"', **kw)
        return result, run.call_args[0][0][2]

    def test_open_and_save_dialogs(self):
        result, script = self.script()
        self.assertEqual(result, "/Users/me/x y.json")
        self.assertIn("choose file with prompt", script)
        self.assertIn('of type {"public.json"}', script)
        self.assertIn('Pick \\"one\\"', script)  # the prompt is escaped
        _, script = self.script(save_as="a.json")
        self.assertIn("choose file name with prompt", script)
        self.assertIn('default name "a.json"', script)

    def test_cancel_gives_none(self):
        for done in (subprocess.CompletedProcess([], 1, stdout=""), subprocess.CompletedProcess([], 0, stdout="\n")):
            with mock.patch.object(self.pm.subprocess, "run", return_value=done):
                self.assertIsNone(self.pm.choose_file("x"))


if __name__ == "__main__":
    unittest.main()
