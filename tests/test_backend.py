import json
from pathlib import Path
import tempfile
import unittest

from cinnamon_customizer.backend import MARKER, PreviewManager, find_theme, generate_css


class Settings:
    def __init__(self, theme="Example"):
        self.theme = theme

    def get_theme(self):
        return self.theme

    def set_theme(self, theme):
        self.theme = theme


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.data = self.root / "data"
        self.system = self.root / "system"
        theme = self.system / "themes" / "Example" / "cinnamon"
        theme.mkdir(parents=True)
        (theme / "cinnamon.css").write_text(".panel-bottom { color: white; }\n")
        (theme / "asset.svg").write_text("<svg/>")
        self.settings = Settings()
        self.reloads = 0
        self.manager = PreviewManager(
            self.settings, self.reload, self.home, self.data, [self.system],
            self.root / "state", dump=lambda: "[theme]\nname='Example'\n",
        )

    def reload(self):
        self.reloads += 1

    def test_preview_updates_from_original_and_reset_restores_theme(self):
        self.manager.apply("#102030", 40)
        state = self.manager.state()
        self.assertEqual(self.settings.theme, state["theme"])
        target = self.home / ".themes" / state["theme"] / "cinnamon"
        self.assertTrue((target / "asset.svg").is_file())
        self.assertIn("rgba(16, 32, 48, 0.40)", (target / "cinnamon.css").read_text())
        self.assertEqual(self.manager.values(), ("#102030", 40))
        self.manager.apply("#ffffff", 0)
        css = (target / "cinnamon.css").read_text()
        self.assertEqual(css.count(MARKER), 1)
        self.assertIn("rgba(255, 255, 255, 0.00)", css)
        self.manager.reset()
        self.assertEqual(self.settings.theme, "Example")
        self.assertIsNone(self.manager.state())
        self.assertEqual(len(list((self.manager.state_dir / "backups").glob("*.dconf"))), 3)
        self.assertEqual(self.reloads, 3)

    def test_failed_backup_never_changes_theme_or_creates_preview(self):
        def fail():
            raise OSError("dconf unavailable")
        self.manager.dump = fail
        with self.assertRaisesRegex(OSError, "dconf unavailable"):
            self.manager.apply("#000000", 50)
        self.assertEqual(self.settings.theme, "Example")
        self.assertIsNone(self.manager.state())

    def test_reload_failure_rolls_back_both_setting_and_css(self):
        self.manager.apply("#123456", 30)
        state = self.manager.state()
        css = self.home / ".themes" / state["theme"] / "cinnamon" / "cinnamon.css"
        before = css.read_text()
        calls = []

        def fail_once():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("D-Bus unavailable")

        self.manager.reload_theme = fail_once
        with self.assertRaisesRegex(RuntimeError, "D-Bus unavailable"):
            self.manager.apply("#ffffff", 90)
        self.assertEqual(css.read_text(), before)
        self.assertEqual(self.settings.theme, state["theme"])
        self.assertEqual(len(calls), 2)

    def test_first_activation_failure_keeps_recovery_information(self):
        calls = []
        def fail_once():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("D-Bus unavailable")
        self.manager.reload_theme = fail_once
        with self.assertRaisesRegex(RuntimeError, "D-Bus unavailable"):
            self.manager.apply("#000000", 20)
        self.assertEqual(self.settings.theme, "Example")
        self.assertIsNotNone(self.manager.state())
        self.manager.reset()

    def test_reset_failure_restores_preview_and_keeps_recovery_information(self):
        self.manager.apply("#123456", 30)
        preview = self.settings.theme
        calls = []

        def fail_once():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("D-Bus unavailable")

        self.manager.reload_theme = fail_once
        with self.assertRaisesRegex(RuntimeError, "D-Bus unavailable"):
            self.manager.reset()
        self.assertEqual(self.settings.theme, preview)
        self.assertIsNotNone(self.manager.state())
        self.assertEqual(len(calls), 2)

    def test_external_theme_is_never_overwritten(self):
        self.manager.apply("#000000", 50)
        self.settings.theme = "Other"
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.apply("#ffffff", 50)
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.reset()
        self.assertEqual(self.settings.theme, "Other")

    def test_damaged_state_cannot_escape_theme_directory(self):
        self.manager.state_dir.mkdir(parents=True)
        self.manager.state_file.write_text(json.dumps({"original": "Example", "theme": "../other"}))
        with self.assertRaises(ValueError):
            self.manager.apply("#000000", 50)

    def test_search_precedence_and_default(self):
        user = self.data / "themes" / "Example" / "cinnamon"
        user.mkdir(parents=True)
        (user / "cinnamon.css").write_text("")
        default = self.system / "cinnamon" / "theme"
        default.mkdir(parents=True)
        (default / "cinnamon.css").write_text("")
        self.assertEqual(find_theme("Example", self.home, self.data, [self.system]), user)
        self.assertEqual(find_theme("", self.home, self.data, [self.system]), default)
        with self.assertRaises(FileNotFoundError):
            find_theme("Missing", self.home, self.data, [self.system])

    def test_rejects_bad_inputs(self):
        for color, opacity in [("red", 50), ("#123456", -1), ("#123456", 101), ("#123456", True)]:
            with self.subTest(color=color, opacity=opacity), self.assertRaises(ValueError):
                generate_css("", color, opacity)
        with self.assertRaises(ValueError):
            find_theme("../other", self.home, self.data, [self.system])


if __name__ == "__main__":
    unittest.main()
