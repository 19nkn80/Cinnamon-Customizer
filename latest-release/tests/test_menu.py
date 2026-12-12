import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cinnamon_customizer.backend import atomic_write
from cinnamon_customizer.menu import CLASSIC_MENU, STANDARD_MENU, MenuManager
from cinnamon_customizer.panels import AppletZoneManager


class Settings:
    def __init__(self, config):
        self.config = config
        self.applets = [f"panel1:left:0:{STANDARD_MENU}:2", "panel1:right:0:clock@x:3"]
        self.next_id = 4
        self.fail_wait = False
        self.wait_calls = 0

    def get_panels(self):
        return ["1:0:bottom"]

    def get_enabled_applets(self):
        return list(self.applets)

    def set_enabled_applets(self, applets):
        old = self.applets[0].split(":")
        new = applets[0].split(":")
        if old[3:5] != new[3:5]:
            path = self.config / old[3] / (old[4] + ".json")
            path.unlink(missing_ok=True)
            new_path = self.config / new[3] / (new[4] + ".json")
            if not new_path.exists():
                new_path.parent.mkdir(parents=True, exist_ok=True)
                new_path.write_text('{"default": true}')
        self.applets = list(applets)

    def allocate_applet_id(self):
        result = str(self.next_id)
        self.next_id += 1
        return result

    def cinnamon_version(self):
        return "6.6.9"

    def wait_for_menu(self, *_args):
        self.wait_calls += 1
        if self.fail_wait and self.wait_calls == 2:
            self.fail_wait = False
            raise RuntimeError("Laden fehlgeschlagen")


class Dock:
    def __init__(self):
        self.calls = []
        self.fail = False

    def prepare_preview(self):
        pass

    def set_menu_mode(self, panel, enabled):
        self.calls.append((panel, enabled))
        if self.fail:
            self.fail = False
            raise RuntimeError("Vorschau fehlgeschlagen")

    def set_menu_size(self, panel, width, height):
        self.calls.append((panel, width, height))


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.config = self.home / "config" / "cinnamon" / "spices"
        self.settings = Settings(self.config)
        self.backups = []
        self.dock = Dock()
        self.manager = MenuManager(self.settings, self.home / "state", lambda: self.backups.append(True),
                                   self.home, self.home / "config", self.dock)
        self.standard = self.config / STANDARD_MENU / "2.json"
        self.standard.parent.mkdir(parents=True)
        self.standard.write_text('{"value":"original"}')

    def test_round_trip_preserves_each_menu_and_position(self):
        self.manager.replace_legacy("1", CLASSIC_MENU)
        self.assertEqual(self.settings.applets[0], f"panel1:left:0:{CLASSIC_MENU}:4")
        self.assertFalse(self.standard.exists())
        classic = self.config / CLASSIC_MENU / "4.json"
        classic.write_text('{"value":"classic"}')
        self.manager.replace_legacy("1", STANDARD_MENU)
        standard = self.config / STANDARD_MENU / "5.json"
        self.assertEqual(standard.read_text(), '{"value":"original"}')
        standard.write_text('{"value":"modified"}')
        self.manager.replace_legacy("1", CLASSIC_MENU)
        self.assertEqual((self.config / CLASSIC_MENU / "6.json").read_text(), '{"value":"classic"}')
        self.manager.replace_legacy("1", STANDARD_MENU)
        self.assertEqual((self.config / STANDARD_MENU / "7.json").read_text(), '{"value":"modified"}')
        self.assertEqual(self.settings.applets[1], "panel1:right:0:clock@x:3")
        self.assertEqual(len(self.backups), 4)

    def test_sizes_are_validated_and_read_per_panel(self):
        self.assertEqual(self.manager.size("1"), (614, 539))
        atomic_write(self.manager.size_file, json.dumps({"panels": {"1": {"width": 720, "height": 600}}}))
        self.assertEqual(self.manager.size("1"), (720, 600))
        self.assertEqual(self.manager.size("2"), (614, 539))
        self.manager.set_size("1", 440, 300)
        self.assertEqual(self.dock.calls[-1], ("1", 440, 300))
        for panel, width, height in [("2", 600, 500), ("1", 439, 500), ("1", 600, True)]:
            with self.assertRaises(ValueError):
                self.manager.set_size(panel, width, height)
        atomic_write(self.manager.size_file, '{"panels":{"1":{"width":2,"height":600}}}')
        with self.assertRaises(ValueError):
            self.manager.size("1")

    def test_layout_reset_preserves_active_menu(self):
        zones = AppletZoneManager(self.settings, self.home / "state", lambda: None)
        zones.apply("1", "center")
        self.manager.replace_legacy("1", CLASSIC_MENU)
        zones.apply("1", "right")
        zones.reset("1")
        self.assertEqual(self.settings.applets, [
            f"panel1:left:0:{CLASSIC_MENU}:4", "panel1:right:0:clock@x:3"])
        self.manager.replace_legacy("1", STANDARD_MENU)
        self.assertEqual(self.settings.applets[0], f"panel1:left:0:{STANDARD_MENU}:5")

    def test_load_failure_restores_menu_and_configuration(self):
        self.settings.fail_wait = True
        with self.assertRaisesRegex(RuntimeError, "vorherige Menü wurde wiederhergestellt"):
            self.manager.replace_legacy("1", CLASSIC_MENU)
        self.assertEqual(self.manager.current("1"), STANDARD_MENU)
        self.assertEqual(self.standard.read_text(), '{"value":"original"}')
        self.assertEqual(self.manager.state()["1"]["last"], self.settings.applets[0])

    def test_external_menu_change_does_not_overwrite_saved_configs(self):
        self.manager.replace_legacy("1", CLASSIC_MENU)
        self.settings.applets[0] = f"panel1:left:0:{CLASSIC_MENU}:40"
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.replace_legacy("1", STANDARD_MENU)
        self.assertIn("original", self.manager.state()["1"]["configs"][STANDARD_MENU][0])

    def test_interrupted_state_write_can_be_recovered(self):
        calls = 0

        def fail_final_write(path, data):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Disk full")
            return atomic_write(path, data)

        with patch("cinnamon_customizer.menu.atomic_write", side_effect=fail_final_write):
            with self.assertRaisesRegex(OSError, "Disk full"):
                self.manager.replace_legacy("1", CLASSIC_MENU)
        self.assertEqual(self.manager.current("1"), CLASSIC_MENU)
        self.manager.replace_legacy("1", STANDARD_MENU)
        self.assertEqual((self.config / STANDARD_MENU / "5.json").read_text(), '{"value":"original"}')

    def test_backup_failure_prevents_replacing_the_menu(self):
        self.manager.backup = lambda: (_ for _ in ()).throw(OSError("Backup failed"))
        with self.assertRaisesRegex(OSError, "Backup failed"):
            self.manager.replace_legacy("1", CLASSIC_MENU)
        self.assertEqual(self.manager.current("1"), STANDARD_MENU)
        self.assertEqual(self.standard.read_text(), '{"value":"original"}')
        self.assertFalse(self.manager.state_file.exists())


    def test_switch_uses_existing_menu_without_replacing_its_settings(self):
        entries = self.settings.get_enabled_applets()
        self.manager.switch("1", CLASSIC_MENU)
        self.assertEqual(self.settings.get_enabled_applets(), entries)
        self.assertEqual(self.standard.read_text(), '{"value":"original"}')
        self.assertEqual(self.manager.current("1"), CLASSIC_MENU)
        self.manager.switch("1", STANDARD_MENU)
        self.assertEqual(self.manager.current("1"), STANDARD_MENU)
        self.assertEqual(self.dock.calls, [("1", True), ("1", False)])

    def test_failed_switch_restores_previous_mode(self):
        self.dock.fail = True
        with self.assertRaisesRegex(RuntimeError, "Vorschau fehlgeschlagen"):
            self.manager.switch("1", CLASSIC_MENU)
        self.assertEqual(self.manager.current("1"), STANDARD_MENU)
        self.assertEqual(self.dock.calls, [("1", True), ("1", False)])

    def test_migrates_old_classic_applet_and_preserves_its_configuration(self):
        self.manager.replace_legacy("1", CLASSIC_MENU)
        classic = self.config / CLASSIC_MENU / "4.json"
        classic.write_text('{"value":"classic"}')
        self.manager.switch("1", CLASSIC_MENU)
        self.assertEqual(self.settings.applets[0], f"panel1:left:0:{STANDARD_MENU}:5")
        self.assertEqual((self.config / STANDARD_MENU / "5.json").read_text(), '{"value":"original"}')
        self.assertEqual(self.manager.state()["1"]["configs"][CLASSIC_MENU][0], '{"value":"classic"}')
        self.assertEqual(self.manager.current("1"), CLASSIC_MENU)

    def test_failed_migration_restores_the_original_classic_applet(self):
        self.manager.replace_legacy("1", CLASSIC_MENU)
        classic = self.config / CLASSIC_MENU / "4.json"
        classic.write_text('{"value":"classic"}')
        self.dock.fail = True
        with self.assertRaisesRegex(RuntimeError, "Vorschau fehlgeschlagen"):
            self.manager.switch("1", CLASSIC_MENU)
        self.assertEqual(self.settings.applets[0], f"panel1:left:0:{CLASSIC_MENU}:6")
        self.assertEqual((self.config / CLASSIC_MENU / "6.json").read_text(), '{"value":"classic"}')
