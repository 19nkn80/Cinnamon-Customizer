"""Exercise live controls in a temporary home and isolated D-Bus session."""

import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    if os.environ.get("GSETTINGS_BACKEND") != "memory":
        raise RuntimeError("Run only with GSETTINGS_BACKEND=memory")
    with tempfile.TemporaryDirectory(prefix="cinnamon-ui-test-") as home:
        os.environ["HOME"] = home
        os.environ["XDG_DATA_HOME"] = str(Path(home) / "data")
        os.environ["XDG_STATE_HOME"] = str(Path(home) / "state")
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, Gio, GLib, Gtk
        from cinnamon_customizer.app import Application, Window

        class Theme:
            def __init__(self):
                self.current = None
                self.calls = []

            def values(self):
                return self.current

            def apply(self, color, opacity):
                self.current = (color, opacity)
                self.calls.append(self.current)

            def state(self):
                return {"theme": "test"} if self.current else None

            def reset(self):
                self.current = None

        class Panels:
            def __init__(self):
                self.current = {"1": 40, "2": 40}
                self.original = {}
                self.calls = []
                self.blocked = None

            def panels(self):
                return [("1", 0, "bottom"), ("2", 0, "left")]

            def size(self, panel_id):
                return self.current[panel_id]

            def apply(self, panel_id, value):
                self.original.setdefault(panel_id, self.current[panel_id])
                self.current[panel_id] = value
                self.calls.append((panel_id, value))

            def state(self):
                return self.original.copy()

            def reset(self, panel_id):
                if panel_id == self.blocked:
                    raise RuntimeError("extern geändert")
                self.current[panel_id] = self.original.pop(panel_id)

        class Dock:
            def __init__(self):
                self.panels = {}
                self.calls = []
                self.count = 0

            def config(self):
                return {"revision": "", "panels": self.panels}

            def apply_radius(self, panel_id, radius):
                self.panels.setdefault(panel_id, {})["radius"] = radius
                self.calls.append(("radius", panel_id, radius))
                return self.revision()

            def apply(self, panel_id, length, gap, reserve):
                self.panels.setdefault(panel_id, {}).update(length=length, gap=gap, reserve=reserve)
                self.calls.append(("dock", panel_id, length, gap, reserve))
                return self.revision()

            def reset_all(self):
                if not self.panels:
                    return None
                self.panels.clear()
                return self.revision()

            def revision(self):
                self.count += 1
                return str(self.count)

            def status(self, revision):
                return {"revision": revision, "errors": {}}

        app = Application()
        assert app.register(None)
        window = Window(app)
        assert [window.notebook.get_tab_label_text(window.notebook.get_nth_page(i))
                for i in range(window.notebook.get_n_pages())] == ["Panel&Dock", "Desktop Hintergrund"]
        theme, panels, dock = Theme(), Panels(), Dock()
        window.manager, window.panel_manager, window.dock_manager = theme, panels, dock
        window.update_panels()
        assert not window.pending and not theme.calls and not panels.calls and not dock.calls
        window.panel_size.set_value(45)
        window.radius.set_value(18)
        window.panel_selector.set_active_id("2")
        window.panel_size.set_value(50)
        window.dock_length.set_value(70)
        window.panel_selector.set_active_id("1")
        assert window.panel_size.get_value() == 45 and window.radius.get_value() == 18
        window.panel_selector.set_active_id("2")
        assert window.panel_size.get_value() == 50 and window.dock_length.get_value() == 70
        window.opacity.set_value(50)

        deadline = time.monotonic() + 4
        while (window.pending or window.dock_timer) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert not window.pending and not window.dock_timer
        assert set(panels.calls) == {("1", 45), ("2", 50)}, panels.calls
        assert ("radius", "1", 18) in dock.calls, dock.calls
        assert ("dock", "2", 70, 0, True) in dock.calls, dock.calls
        assert theme.calls and theme.calls[-1][1] == 50

        window.panel_size.set_value(55)
        window.reset_all(None)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert panels.current == {"1": 40, "2": 40} and not panels.original
        assert theme.current is None and not dock.panels and not window.pending
        assert ("2", 55) not in panels.calls, "reset did not cancel a pending edit"
        assert "Alle Änderungen zurückgesetzt" in window.status.get_text()

        source = Path(home) / "wallpaper.png"
        image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 2, 2)
        image.fill(0x33AAFFFF)
        image.savev(str(source), "png", [], [])
        backgrounds = window.background_manager
        backups = []
        backgrounds.backup = lambda: backups.append(True)
        with patch("cinnamon_customizer.app.Gtk.FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = Gtk.ResponseType.ACCEPT
            chooser.return_value.get_filename.return_value = str(source)
            window.background_add.clicked()
            chooser.return_value.destroy.assert_called_once()
        copy = window.background_list.get_selected_row().image_path
        assert copy.exists() and copy != source
        settings = backgrounds.settings
        settings.set_value("slideshow", True)
        old_uri = settings.picture_uri()
        window.confirm = lambda _message: False
        window.background_apply.clicked()
        assert settings.picture_uri() == old_uri and settings.slideshow_enabled()
        window.confirm = lambda _message: True
        window.background_apply.clicked()
        assert settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri()
        assert not settings.slideshow_enabled()
        window.reset_all(None)
        assert settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri(), "panel reset changed wallpaper"
        window.confirm = lambda _message: False
        window.background_remove.clicked()
        assert copy.exists() and settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri()
        window.confirm = lambda _message: True
        window.background_remove.clicked()
        assert not copy.exists() and source.exists()
        assert settings.picture_uri() == "" and settings.picture_options() == "none"
        assert len(backups) == 2

        panels.current.update({"1": 45, "2": 50})
        panels.original.update({"1": 40, "2": 40})
        panels.blocked = "1"
        window.reset_all(None)
        assert panels.current == {"1": 45, "2": 40}
        assert "extern geändert" in window.status.get_text()

        window.panel_size.set_value(43)
        assert window.on_close(None) is False
        assert panels.current["2"] == 43, "closing lost a pending edit"
        window.radius.set_value(22)
        closed = []
        window.connect("destroy", lambda *_args: closed.append(True))
        assert window.on_close(None) is True
        deadline = time.monotonic() + 2
        while not closed and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert closed and ("radius", "2", 22) in dock.calls
        print("GTK tabs, backgrounds, live updates, conflict-aware reset and close: OK")


if __name__ == "__main__":
    main()
