import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from cinnamon_customizer.background import BackgroundManager


class Settings:
    def __init__(self):
        self.values = {"uri": "file:///original.png", "options": "zoom", "opacity": 100, "slideshow": False}
        self.fail_once = None

    def picture_uri(self):
        return self.value("uri")

    def picture_options(self):
        return self.value("options")

    def picture_opacity(self):
        return self.value("opacity")

    def slideshow_enabled(self):
        return self.value("slideshow")

    def value(self, key):
        return self.values[key]

    def check_writable(self, key):
        pass

    def set_value(self, key, value):
        self.values[key] = value
        if self.fail_once == key:
            self.fail_once = None
            raise RuntimeError("Schreibfehler")


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "Bild mit Leerzeichen.png"
        image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 2, 2)
        image.fill(0xFF0000FF)
        image.savev(str(self.source), "png", [], [])
        self.settings = Settings()
        self.backups = []
        self.manager = BackgroundManager(self.settings, self.root / "data", lambda: self.backups.append(True))

    def test_copy_apply_and_remove_active_without_touching_original(self):
        image = self.manager.add(self.source)
        self.assertNotEqual(image, self.source)
        self.assertEqual(image.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.manager.images(), [image])
        self.manager.apply(image)
        self.assertEqual(self.settings.picture_uri(), Gio.File.new_for_path(str(image)).get_uri())
        with self.assertRaisesRegex(RuntimeError, "Bestätigung"):
            self.manager.remove(image)
        self.manager.remove(image, clear_active=True)
        self.assertEqual(self.settings.values, {"uri": "", "options": "none", "opacity": 100, "slideshow": False})
        self.assertFalse(image.exists())
        self.assertTrue(self.source.exists())
        self.assertEqual(len(self.backups), 2)

    def test_slideshow_requires_confirmation_and_preserves_settings_on_failure(self):
        image = self.manager.add(self.source)
        self.settings.values.update(slideshow=True, options="none", opacity=0)
        previous = self.settings.values.copy()
        with self.assertRaisesRegex(RuntimeError, "bestätigt"):
            self.manager.apply(image)
        self.assertEqual(self.settings.values, previous)
        self.assertEqual(self.backups, [])
        self.settings.fail_once = "uri"
        with self.assertRaisesRegex(RuntimeError, "Schreibfehler"):
            self.manager.apply(image, stop_slideshow=True)
        self.assertEqual(self.settings.values, previous)
        self.manager.apply(image, stop_slideshow=True)
        self.assertFalse(self.settings.slideshow_enabled())
        self.assertEqual(self.settings.picture_options(), "zoom")
        self.assertEqual(self.settings.picture_opacity(), 100)

    def test_active_removal_failure_restores_background(self):
        image = self.manager.add(self.source)
        self.manager.apply(image)
        self.settings.values["slideshow"] = True
        previous = self.settings.values.copy()
        with patch.object(Path, "unlink", side_effect=OSError("Löschen fehlgeschlagen")):
            with self.assertRaisesRegex(OSError, "Löschen fehlgeschlagen"):
                self.manager.remove(image, clear_active=True)
        self.assertEqual(self.settings.values, previous)
        self.assertTrue(image.exists())

    def test_backup_failure_prevents_background_changes(self):
        image = self.manager.add(self.source)
        previous = self.settings.values.copy()
        def fail_backup():
            raise RuntimeError("Backup fehlgeschlagen")

        self.manager.backup = fail_backup
        with self.assertRaisesRegex(RuntimeError, "Backup fehlgeschlagen"):
            self.manager.apply(image)
        self.assertEqual(self.settings.values, previous)

    def test_rejects_invalid_images_unowned_paths_and_symlinks(self):
        invalid = self.root / "bad.png"
        invalid.write_text("not an image")
        with self.assertRaises(GLib.Error):
            self.manager.add(invalid)
        image = self.manager.add(self.source)
        with self.assertRaises(ValueError):
            self.manager.remove(self.source)
        link = self.manager.directory / ("0" * 32 + "-link.png")
        link.symlink_to(self.source)
        self.assertEqual(self.manager.images(), [image])
        with self.assertRaises(ValueError):
            self.manager.remove(link)
        self.assertTrue(self.source.exists())

    def test_name_collision_does_not_remove_existing_copy(self):
        image = self.manager.add(self.source)
        with patch("cinnamon_customizer.background.uuid.uuid4") as generate:
            generate.return_value.hex = image.name[:32]
            with self.assertRaises(FileExistsError):
                self.manager.add(self.source)
        self.assertTrue(image.exists())


if __name__ == "__main__":
    unittest.main()
