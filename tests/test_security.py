"""Hostile or malformed values must never reach a SwiftBar menu line, AppleScript or the file system."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plugin import live_chart, load_plugin


class SecurityCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.pm = load_plugin(self._tmp.name)
        self.pm._LANG = "en"


class MenuParamTests(SecurityCase):
    def test_act_builds_the_expected_attributes(self):
        with mock.patch.object(self.pm, "SCRIPT", "/Users/me/My Plugins/prices.1m.py"):
            line = self.pm.act("set_qty", "BTC-USD", -1)
        self.assertEqual(
            line,
            f'bash="{self.pm.sys.executable}" param1="/Users/me/My Plugins/prices.1m.py" '
            'param2="set_qty" param3="BTC-USD" param4="-1" terminal=false refresh=true',
        )

    def test_unsafe_values_are_refused(self):
        for bad in ('a"b', "a|b", "a\\b", "a\nb", "a\rb", "a\tb", 'x" bash="/bin/evil', "x\x00y", "a b"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.pm.act("set_qty", bad)
            with mock.patch.object(self.pm, "SCRIPT", f"/tmp/{bad}/prices.1m.py"), self.assertRaises(ValueError):
                self.pm.act("toggle_total")

    def test_ordinary_values_pass(self):
        for ok in ("QQQI", "BTC-USD", "^GSPC", "EURUSD=X", "BRK.B", 900, -1, "auto", "Glass", "Blow", "ru", "Σ é ₿"):
            self.assertIn(f'"{ok}"', self.pm.act("x", ok))

    def test_hostile_config_never_adds_attributes_to_menu_lines(self):
        hostile = [
            {"sym": 'A" bash="/bin/evil', "icon": "x", "qty": 1},
            {"sym": "QQQI\nbash=/bin/evil", "icon": "x", "qty": 1},
            {"sym": "QQQI", "icon": 'I" | bash="/bin/evil', "qty": 1, "cost": 0, "bar": True, "alerts": []},
        ]
        self.pm.save_json(self.pm.CONF, {"tickers": hostile, "lang": "en", "sound": '"; do shell script "x'})
        chart = live_chart(49.0, 50.0)
        buf = io.StringIO()
        with (
            mock.patch.object(self.pm, "get_chart", return_value=chart),
            mock.patch.object(self.pm, "fetch_latest_tag", return_value=None),
            contextlib.redirect_stdout(buf),
        ):
            self.pm.render()
        for line in buf.getvalue().splitlines():
            attributes = line.partition(" | ")[2]  # the label before the pipe is plain text; only this part is parsed
            self.assertLessEqual(attributes.count("bash="), 1, msg=line)
            self.assertEqual(line.count("|"), 1 if attributes else 0, msg=line)  # no injected second separator
            self.assertNotIn('"/bin/evil', line)
        saved = self.pm.load_conf()
        self.assertEqual([t["sym"] for t in saved["tickers"]], ["QQQI"])  # the two malformed symbols are dropped
        self.assertEqual(saved["sound"], self.pm.DEFAULT_CONF["sound"])


class AppleScriptTests(SecurityCase):
    def test_esc_neutralizes_everything_that_can_end_a_literal(self):
        for raw in (
            'a"b',
            "a\\b",
            "a\nb",
            "a\rb",
            "a\tb",
            'x" & (do shell script "id") & "',
            "a\x00b",
            "a b",
            "a\x85b",
        ):
            out = self.pm.esc(raw)
            self.assertTrue(out.isprintable(), msg=repr(out))
            self.assertNotIn("\n", out)
            # every quote that is left must be escaped, i.e. preceded by an odd number of backslashes
            for i, ch in enumerate(out):
                if ch == '"':
                    n = len(out[:i]) - len(out[:i].rstrip("\\"))
                    self.assertEqual(n % 2, 1, msg=out)

    def test_hostile_text_stays_inside_the_dialog_string(self):
        done = self.pm.subprocess.CompletedProcess([], 0, stdout="")
        with mock.patch.object(self.pm.subprocess, "run", return_value=done) as run:
            self.pm.message('hi" & (do shell script "id") & "\r')
        script = run.call_args[0][0][2]
        self.assertNotIn("\r", script)
        self.assertIn('hi\\" & (do shell script \\"id\\") & \\"\\r', script)


class SoundTests(SecurityCase):
    def test_sound_names_cannot_be_paths(self):
        with (
            mock.patch.object(self.pm.subprocess, "Popen") as popen,
            mock.patch.object(self.pm.os.path, "exists", return_value=True),
        ):
            for bad in ("../../etc/passwd", "/tmp/x", "a/b", "..", "", "x" * 41, 'a"b', "a\nb"):
                self.pm.play_sound(bad)
            popen.assert_not_called()
            self.pm.play_sound("Glass")
            self.pm.play_sound("Basso 2")
            self.assertEqual(popen.call_count, 2)

    def test_set_sound_rejects_paths_and_the_config_cleaner_resets_them(self):
        self.pm.save_json(self.pm.CONF, {"tickers": [], "sound": "Ping"})
        with mock.patch.object(self.pm, "play_sound"):
            self.pm.handle(["set_sound", "../../etc/passwd"])
        self.assertEqual(json.loads(Path(self.pm.CONF).read_text())["sound"], "Ping")  # unchanged
        for bad in ("../x", "/tmp/x", 5, ["Glass"], "x" * 50):
            conf = self.pm.clean_conf({"tickers": [], "sound": bad})
            self.assertEqual(conf["sound"], self.pm.DEFAULT_CONF["sound"], msg=repr(bad))
        for good in ("Glass", "Basso", None):
            self.assertEqual(self.pm.clean_conf({"tickers": [], "sound": good})["sound"], good)


if __name__ == "__main__":
    unittest.main()
