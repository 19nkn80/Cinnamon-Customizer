import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cinnamon_customizer.dock import DockManager, EXTENSION_ID, EXTENSION_SOURCE


class Settings:
    def __init__(self):
        self.extensions = ["another-extension@example"]
        self.version = "6.6.9"
        self.fail_enable = False
        self.autohide = ["1:false", "2:false"]
        self.reloaded = []

    def cinnamon_version(self):
        return self.version

    def get_enabled_extensions(self):
        return list(self.extensions)

    def get_panels_autohide(self):
        return list(self.autohide)

    def set_enabled_extensions(self, extensions):
        if self.fail_enable:
            raise RuntimeError("Aktivierung fehlgeschlagen")
        self.extensions = list(extensions)

    def reload_extension(self, extension_id):
        self.reloaded.append(extension_id)


class Panels:
    def panels(self):
        return [("1", 0, "bottom"), ("2", 0, "left")]


class DockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.settings = Settings()
        self.backups = []
        self.manager = DockManager(self.settings, Panels(), root / "data", root / "state",
                                   lambda: self.backups.append(True))

    def test_apply_and_reset_preserve_other_panels_and_extensions(self):
        first = self.manager.apply("1", 60, 15, True)
        self.assertIn(EXTENSION_ID, self.settings.extensions)
        self.assertIn("another-extension@example", self.settings.extensions)
        self.assertTrue((self.manager.extension_dir / "extension.js").is_file())
        second = self.manager.apply("2", 45, 10, False)
        self.assertNotEqual(first, second)
        config = self.manager.config()
        self.assertEqual(config["panels"]["1"], {"length": 60, "gap": 15, "reserve": True})
        self.assertEqual(config["panels"]["2"], {"length": 45, "gap": 10, "reserve": False})
        self.manager.reset("1")
        self.assertEqual(set(self.manager.config()["panels"]), {"2"})
        self.assertEqual(len(self.backups), 3)

    def test_enable_failure_restores_previous_configuration(self):
        self.manager.config_file.parent.mkdir(parents=True)
        previous = {"revision": "old", "panels": {"2": {"length": 80, "gap": 10, "reserve": False}}}
        self.manager.config_file.write_text(json.dumps(previous))
        self.settings.fail_enable = True
        with self.assertRaisesRegex(RuntimeError, "Aktivierung"):
            self.manager.apply("1", 60, 15, True)
        self.assertEqual(self.manager.config(), previous)
        self.assertNotIn(EXTENSION_ID, self.settings.extensions)

    def test_rejects_existing_unowned_extension_and_other_versions(self):
        self.manager.extension_dir.mkdir(parents=True)
        (self.manager.extension_dir / "extension.js").write_text("unowned")
        with self.assertRaises(RuntimeError):
            self.manager.apply("1", 60, 10, True)
        self.assertEqual((self.manager.extension_dir / "extension.js").read_text(), "unowned")
        self.settings.version = "6.4.0"
        with self.assertRaisesRegex(RuntimeError, "nur Cinnamon 6.6"):
            self.manager.apply("1", 60, 10, True)

    def test_invalid_inputs_and_bad_configuration_are_not_written(self):
        for values in ((24, 10, True), (101, 10, True), (50, -1, True),
                       (50, 101, False), (50, 10, "yes"), (True, 10, False)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.manager.apply("1", *values)
        with self.assertRaises(ValueError):
            self.manager.apply("99", 50, 10, True)
        self.assertFalse(self.manager.extension_dir.exists())
        self.assertFalse(self.manager.config_file.exists())

    def test_autohide_is_rejected_without_changing_configuration(self):
        self.settings.autohide = ["1:intel"]
        with self.assertRaisesRegex(RuntimeError, "Ausblenden"):
            self.manager.apply("1", 50, 10, True)
        self.assertFalse(self.manager.config_file.exists())
        self.assertFalse(self.manager.extension_dir.exists())
        self.assertEqual(self.backups, [])

    def test_status_is_matched_to_revision(self):
        self.manager.status_file.parent.mkdir(parents=True)
        self.manager.status_file.write_text(json.dumps({"revision": "first", "errors": {}}))
        self.assertIsNone(self.manager.status("other"))
        self.assertEqual(self.manager.status("first")["errors"], {})

    def test_radius_only_preserves_other_panels_and_existing_geometry(self):
        self.manager.apply_radius("1", 14)
        self.assertEqual(self.manager.config()["panels"]["1"], {"radius": 14})
        self.manager.apply("1", 50, 5, True)
        self.assertEqual(self.manager.config()["panels"]["1"],
                         {"radius": 14, "length": 50, "gap": 5, "reserve": True})
        self.manager.apply_radius("2", 7)
        self.manager.reset_all()
        self.assertEqual(self.manager.config()["panels"], {})

    def test_known_previous_extension_is_upgraded_and_reloaded(self):
        self.manager.extension_dir.mkdir(parents=True)
        (self.manager.extension_dir / "metadata.json").write_bytes((EXTENSION_SOURCE / "metadata.json").read_bytes())
        old_script = b"known previous extension"
        (self.manager.extension_dir / "extension.js").write_bytes(old_script)
        self.settings.extensions.append(EXTENSION_ID)
        digest = hashlib.sha256(old_script).hexdigest()
        for constant in ("PREVIOUS_EXTENSION_HASH", "PREVIOUS_RADIUS_EXTENSION_HASH",
                         "PREVIOUS_PADDING_EXTENSION_HASH", "PREVIOUS_GTK_EXTENSION_HASH",
                         "PREVIOUS_DIRECT_PREVIEW_EXTENSION_HASH", "PREVIOUS_ANIMATED_PREVIEW_EXTENSION_HASH",
                         "PREVIOUS_GEOMETRY_FIX_EXTENSION_HASH", "PREVIOUS_ZONES_EXTENSION_HASH",
                         "PREVIOUS_GROUPS_EXTENSION_HASH", "PREVIOUS_SYSTEM_GAP_EXTENSION_HASH",
                         "PREVIOUS_BUTTON_GAP_EXTENSION_HASH", "PREVIOUS_MENU_EXTENSION_HASH",
                         "PREVIOUS_CLASSIC_VIEW_EXTENSION_HASH", "PREVIOUS_CLASSIC_LAYOUT_EXTENSION_HASH",
                         "PREVIOUS_CLASSIC_CATEGORIES_EXTENSION_HASH", "PREVIOUS_CLASSIC_RESIZE_EXTENSION_HASH",
                         "PREVIOUS_CLASSIC_SCROLL_EXTENSION_HASH", "PREVIOUS_CLASSIC_COLUMNS_EXTENSION_HASH",
                         "PREVIOUS_CLASSIC_ALIGNMENT_EXTENSION_HASH"):
            with self.subTest(constant=constant):
                (self.manager.extension_dir / "extension.js").write_bytes(old_script)
                self.settings.reloaded.clear()
                with patch(f"cinnamon_customizer.dock.{constant}", digest):
                    self.manager.apply_radius("1", 15)
                self.assertEqual((self.manager.extension_dir / "extension.js").read_bytes(),
                                 (EXTENSION_SOURCE / "extension.js").read_bytes())
                self.assertEqual(self.settings.reloaded, [EXTENSION_ID])

    def test_preview_activates_once_without_persisting_intermediate_values(self):
        connection = Mock()
        introspection = Mock()
        introspection.unpack.return_value = ('<interface name="io.github.CinnamonCustomizer"/>',)
        accepted = Mock()
        accepted.unpack.return_value = ("{}",)
        connection.call_sync.side_effect = [introspection, accepted, accepted, None]
        with patch("cinnamon_customizer.dock.Gio.bus_get_sync", return_value=connection):
            self.manager.preview({"panels": {"1": {"radius": 10}}})
            self.manager.preview({"panels": {"1": {"radius": 20}}})
            self.manager.clear_preview()
        self.assertIn(EXTENSION_ID, self.settings.extensions)
        self.assertEqual(len(self.backups), 1)
        self.assertFalse(self.manager.config_file.exists())
        self.assertEqual([call.args[3] for call in connection.call_sync.call_args_list],
                         ["Introspect", "Preview", "Preview", "ClearPreview"])

    def test_preview_reports_extension_errors(self):
        connection = Mock()
        connection.call_sync.return_value.unpack.return_value = ('{"1":"Panel ist nicht vorhanden"}',)
        self.manager.preview_connection = connection
        with self.assertRaisesRegex(RuntimeError, "Panel ist nicht vorhanden"):
            self.manager.preview({"panels": {"1": {"radius": 20}}})
        self.assertFalse(self.manager.config_file.exists())

    def test_rejects_modified_extension_even_with_matching_metadata(self):
        self.manager.extension_dir.mkdir(parents=True)
        (self.manager.extension_dir / "metadata.json").write_bytes((EXTENSION_SOURCE / "metadata.json").read_bytes())
        (self.manager.extension_dir / "extension.js").write_text("modified")
        with self.assertRaisesRegex(RuntimeError, "nicht überschrieben"):
            self.manager.apply_radius("1", 15)
        self.assertEqual((self.manager.extension_dir / "extension.js").read_text(), "modified")


if __name__ == "__main__":
    unittest.main()
