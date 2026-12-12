import json
from pathlib import Path
import tempfile
import unittest

from cinnamon_customizer.panels import PanelSizeManager, parse_panels


class PanelSettings:
    def __init__(self):
        self.panels = ["1:0:bottom", "2:1:left"]
        self.sizes = ["1:40", "2:50", "3:45"]
        self.fail_write = False

    def get_panels(self):
        return list(self.panels)

    def get_panel_sizes(self):
        return list(self.sizes)

    def set_panel_sizes(self, sizes):
        if self.fail_write:
            raise RuntimeError("Schreiben fehlgeschlagen")
        self.sizes = list(sizes)


class PanelSizeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = PanelSettings()
        self.backups = []
        self.manager = PanelSizeManager(
            self.settings, Path(self.temp.name), lambda: self.backups.append(list(self.settings.sizes)),
        )

    def test_change_and_reset_only_the_selected_panel(self):
        self.manager.apply("1", 55)
        self.manager.apply("1", 60)
        self.manager.apply("2", 25)
        self.settings.sizes.append("4:42")
        self.manager.reset("1")
        self.assertEqual(set(self.settings.sizes), {"1:40", "2:25", "3:45", "4:42"})
        self.manager.reset("2")
        self.assertEqual(set(self.settings.sizes), {"1:40", "2:50", "3:45", "4:42"})
        self.assertEqual(len(self.backups), 5)
        self.assertEqual(self.manager.state(), {})

    def test_absent_size_is_restored_as_absent(self):
        self.settings.sizes = ["2:50"]
        self.assertEqual(self.manager.size("1"), 40)
        self.manager.apply("1", 35)
        self.manager.reset("1")
        self.assertEqual(self.settings.sizes, ["2:50"])

    def test_external_change_is_not_overwritten(self):
        self.manager.apply("1", 30)
        self.settings.sizes = ["1:45", "2:50"]
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.apply("1", 35)
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.reset("1")
        self.assertEqual(self.settings.sizes[0], "1:45")

    def test_external_deletion_is_not_mistaken_for_pending_value(self):
        self.manager.apply("1", 30)
        self.settings.sizes = ["2:50"]
        with self.assertRaisesRegex(RuntimeError, "extern geändert"):
            self.manager.reset("1")

    def test_failed_write_keeps_recovery_record(self):
        self.manager.apply("1", 30)
        self.settings.fail_write = True
        with self.assertRaisesRegex(RuntimeError, "Schreiben fehlgeschlagen"):
            self.manager.apply("1", 35)
        record = self.manager.state()["1"]
        self.assertEqual(record["last"], "1:30")
        self.assertEqual(record["pending"], "1:35")
        self.settings.fail_write = False
        self.manager.reset("1")
        self.assertIn("1:40", self.settings.sizes)

    def test_backup_failure_prevents_writes(self):
        def fail():
            raise OSError("Backup fehlgeschlagen")
        self.manager.backup = fail
        with self.assertRaises(OSError):
            self.manager.apply("1", 30)
        self.assertEqual(self.settings.sizes, ["1:40", "2:50", "3:45"])
        self.assertFalse(self.manager.state_file.exists())

    def test_interrupted_journal_after_write_can_be_reset(self):
        save = self.manager.save_state
        calls = []

        def fail_after_write(state):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("Speichern fehlgeschlagen")
            save(state)

        self.manager.save_state = fail_after_write
        with self.assertRaises(OSError):
            self.manager.apply("1", 30)
        self.assertIn("1:30", self.settings.sizes)
        self.manager.save_state = save
        self.manager.reset("1")
        self.assertIn("1:40", self.settings.sizes)

    def test_invalid_or_duplicate_configuration_is_rejected(self):
        for entries in (["bad"], ["1:0:top", "1:1:bottom"], ["1:0:unknown"]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                parse_panels(entries)
        self.settings.sizes = ["1:40", "1:50"]
        with self.assertRaises(ValueError):
            self.manager.apply("1", 20)
        for size in (19, 61, True):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.manager.apply("1", size)

    def test_corrupt_state_is_rejected(self):
        self.manager.state_file.write_text(json.dumps({"1": {"original": "2:40", "last": "1:50", "pending": None}}))
        with self.assertRaises(ValueError):
            self.manager.apply("1", 30)


if __name__ == "__main__":
    unittest.main()


class AppletZoneTests(unittest.TestCase):
    def test_align_and_reset_keep_other_panels_and_order(self):
        from cinnamon_customizer.panels import AppletZoneManager, align_entries

        class Settings(PanelSettings):
            applets = [
                "panel1:right:0:a@x:1", "panel2:left:0:z@x:9", "panel1:left:0:b@x:2",
                "panel1:center:0:c@x:3", "panel1:right:1:d@x:4",
            ]

            def get_enabled_applets(self):
                return list(self.applets)

            def set_enabled_applets(self, applets):
                self.applets = list(applets)

        self.assertEqual(
            align_entries(Settings.applets, "1", "center")[0], "panel1:center:2:a@x:1")
        settings = Settings()
        original = list(settings.applets)
        with tempfile.TemporaryDirectory() as temp:
            backups = []
            manager = AppletZoneManager(settings, Path(temp), lambda: backups.append(True))
            manager.apply("1", "right")
            self.assertEqual(manager.zone("1"), "right")
            self.assertEqual(settings.applets[1], original[1])
            self.assertEqual([e.split(":")[3] for e in sorted(
                (e for e in settings.applets if e.startswith("panel1")), key=lambda e: int(e.split(":")[2]))],
                ["b@x", "c@x", "a@x", "d@x"])
            settings.applets[0] = "panel1:left:9:a@x:1"
            with self.assertRaises(RuntimeError):
                manager.reset("1")
            settings.applets[0] = manager.state()["1"]["last"][0]
            manager.reset("1")
            self.assertEqual(settings.applets, original)
            self.assertEqual(manager.state(), {})
