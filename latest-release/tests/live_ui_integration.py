"""Exercise live controls in a temporary home and isolated D-Bus session."""

import os
from pathlib import Path
import sys
import tempfile
import threading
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
        gi.require_version("Gtk", "4.0")
        from gi.repository import GdkPixbuf, Gio, GLib, Gtk
        from cinnamon_customizer.app import Application

        class Theme:
            def __init__(self):
                self.current = None
                self.calls = []
                self.times = []

            def values(self):
                return self.current

            def apply(self, color, opacity):
                self.current = (color, opacity)
                self.calls.append(self.current)
                self.times.append(time.monotonic())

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
                self.previews = []
                self.cleared = 0
                self.count = 0

            def preview(self, values):
                self.previews.append(values)

            def clear_preview(self):
                self.cleared += 1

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

            def apply_groups(self, panel_id, groups):
                self.panels.setdefault(panel_id, {})["groups"] = groups
                self.calls.append(("groups", panel_id, groups))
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
        app.activate()
        window = app.props.active_window
        assert window is not None and window.get_visible()

        def wait_for_idle():
            deadline = time.monotonic() + 5
            while (window.pending or window.inflight or window.dock_timer or window.reset_requested):
                assert time.monotonic() < deadline, "Vorschau wurde nicht abgeschlossen"
                GLib.MainContext.default().iteration(False)
                time.sleep(.005)

        assert [window.notebook.get_tab_label_text(window.notebook.get_nth_page(i))
                for i in range(window.notebook.get_n_pages())] == ["Panel&Dock", "Classic Menu", "Desktop Hintergrund"]
        menu_page = window.notebook.get_nth_page(1)
        assert all(widget.is_ancestor(menu_page) for widget in (
            window.menu_panel_selector, window.menu_switch, window.menu_width, window.menu_height,
            window.menu_size_apply, window.group_scales["menu"]))
        assert not window.group_scales["apps"].is_ancestor(menu_page)
        assert window.menu_switch.get_prev_sibling().get_text() == "Modern"
        assert window.menu_switch.get_next_sibling().get_text() == "Klassisch"
        assert window.menu_width.get_parent() != window.menu_height.get_parent()
        assert window.menu_width.get_prev_sibling().get_text() == "Breite"
        assert window.menu_height.get_prev_sibling().get_text() == "Höhe"

        from cinnamon_customizer.menu import CLASSIC_MENU, STANDARD_MENU
        from cinnamon_customizer.backend import atomic_write

        class Menus:
            def __init__(self):
                self.selected = STANDARD_MENU
                self.calls = []
                self.size_file = real_menu_manager.size_file
                self.fail = False

            def current(self, panel_id):
                return self.selected

            def switch(self, panel_id, target):
                self.calls.append((panel_id, target))
                if self.fail:
                    raise RuntimeError("Wechsel fehlgeschlagen")
                self.selected = target

            def size(self, panel_id):
                return real_menu_manager.size(panel_id)

            def set_size(self, panel_id, width, height):
                self.calls.append((panel_id, width, height))

        real_menu_manager = window.menu_manager
        menus = Menus()
        window.menu_manager = menus
        window.update_selected_panel()
        panel_id = window.panel_selector.get_active_id()
        assert not window.menu_switch.get_active()
        window.menu_switch.set_active(True)
        wait_for_idle()
        assert menus.calls == [(panel_id, CLASSIC_MENU)]
        assert window.menu_switch.get_active()
        assert window.root.get_sensitive()
        window.menu_switch.set_active(False)
        wait_for_idle()
        assert menus.calls[-1] == (panel_id, STANDARD_MENU)
        assert not window.menu_switch.get_active()
        menus.fail = True
        window.menu_switch.set_active(True)
        wait_for_idle()
        assert not window.menu_switch.get_active()
        assert "Wechsel fehlgeschlagen" in window.status.get_text()
        menus.fail = False
        window.menu_switch.set_active(True)
        wait_for_idle()
        assert window.menu_switch.get_active()
        atomic_write(menus.size_file, '{"panels": {"' + panel_id + '": {"width": 700, "height": 550}}}')
        deadline = time.monotonic() + 5
        while window.menu_width.get_value_as_int() != 700:
            assert time.monotonic() < deadline, "Menügröße nach Ziehen nicht aktualisiert"
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert window.menu_height.get_value_as_int() == 550
        window.menu_width.set_value(720)
        window.menu_height.set_value(600)
        window.menu_size_apply.emit("clicked")
        wait_for_idle()
        assert menus.calls[-1] == (panel_id, 720, 600)
        window.menu_manager = real_menu_manager

        original_theme = window.settings.get_theme()
        window.dock_manager.preview = lambda _values: None
        window.dock_manager.clear_preview = lambda: None
        window.manager.reload_theme = lambda: None
        window.opacity.set_value(60)
        wait_for_idle()
        assert window.manager.values()[1] == 60
        assert window.settings.get_theme() == window.manager.state()["theme"]
        assert list((Path(home) / "state" / "cinnamon-customizer" / "backups").glob("*.dconf"))
        window.reset_all(None)
        wait_for_idle()
        assert window.settings.get_theme() == original_theme and window.manager.state() is None

        theme, panels, dock = Theme(), Panels(), Dock()
        window.manager, window.panel_manager, window.dock_manager = theme, panels, dock
        window.update_panels()
        window.menu_panel_selector.set_active_id("2")
        assert window.panel_selector.get_active_id() == "2"
        dock.panels["2"] = {"groups": {"apps": 12}}
        window.group_scales["menu"].set_value(33)
        wait_for_idle()
        assert dock.panels["2"]["groups"] == {"apps": 12, "menu": 33}
        dock.panels.clear()
        dock.calls.clear()
        dock.previews.clear()
        window.panel_selector.set_active_id("1")
        assert window.menu_panel_selector.get_active_id() == "1"
        assert not window.pending and not theme.calls and not panels.calls and not dock.calls
        setting_thread = threading.Thread(target=lambda: window.settings.set_theme("worker-theme-test"))
        setting_thread.start()
        setting_thread.join()
        deadline = time.monotonic() + 2
        while "worker-theme-test" not in window.theme_label.get_text() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert "worker-theme-test" in window.theme_label.get_text()
        window.loading = True
        for scale, value in ((window.opacity, 40), (window.panel_size, 35),
                             (window.radius, 15), (window.dock_length, 65), (window.dock_gap, 20)):
            previous = scale.get_value()
            assert scale.get_draw_value()
            scale.set_value(value)
            assert scale.get_layout().get_text() == str(value)
            scale.set_value(previous)
        window.loading = False

        started = threading.Event()
        released = threading.Event()
        finished = threading.Event()
        ticks = []
        original_apply = theme.apply

        def slow_apply(color, opacity):
            started.set()
            released.wait(2)
            finished.set()
            original_apply(color, opacity)

        theme.apply = slow_apply
        window.opacity.set_value(30)

        def tick():
            if started.is_set() and not released.is_set() and not finished.is_set():
                ticks.append(time.monotonic())
                window.opacity.set_value(32 if len(ticks) % 2 else 33)
            return not released.is_set() and not finished.is_set()

        GLib.timeout_add(10, tick)
        deadline = time.monotonic() + 4
        while not started.is_set() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert started.is_set()
        window.opacity.set_value(31)
        window.opacity.set_value(32)
        window.opacity.set_value(33)
        end = time.monotonic() + .25
        while time.monotonic() < end and not finished.is_set():
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        window.opacity.set_value(33)
        released.set()
        assert len(ticks) >= 5, (
            f"GTK blockiert während einer langsamen Theme-Anwendung: "
            f"ticks={len(ticks)}, started={started.is_set()}, pending={window.pending}, inflight={window.inflight}"
        )
        print(f"UI-Timer während langsamer Vorschau: {len(ticks)} Ereignisse, "
              f"maximaler Abstand {max(b - a for a, b in zip(ticks, ticks[1:])) * 1000:.1f} ms")
        while (window.pending or window.inflight) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert not window.pending and window.inflight is None
        assert [call[1] for call in theme.calls] == [30, 33], theme.calls
        theme.apply = original_apply
        theme.calls.clear()
        theme.times.clear()

        controllers = window.opacity.observe_controllers()
        drag = next(controllers.get_item(i) for i in range(controllers.get_n_items())
                    if isinstance(controllers.get_item(i), Gtk.GestureDrag))
        drag.emit("drag-begin", 0.0, 0.0)
        assert window.opacity in window.dragging
        for latest in range(16):
            window.opacity.set_value(20 + latest)
            window.panel_size.set_value(25 + latest)
            window.radius.set_value(10 + latest)
            window.dock_length.set_value(35 + latest)
            window.dock_gap.set_value(10 + latest)
            deadline = time.monotonic() + .05
            while time.monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                time.sleep(.005)
        assert not theme.calls and not panels.calls and not dock.calls, "Beim Ziehen wurde dauerhaft gespeichert"
        assert len(dock.previews) >= 3, "Keine direkte Vorschau während des Ziehens"
        assert dock.previews[-1]["opacity"] == 20 + latest
        assert dock.previews[-1]["panels"]["1"]["thickness"] == 25 + latest
        drag.emit("drag-end", 0.0, 0.0)
        assert not window.dragging
        deadline = time.monotonic() + 2
        while (window.pending or window.inflight or window.dock_timer) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert not window.pending and not window.inflight and not window.dock_timer
        assert theme.calls[-1][1] == 20 + latest
        assert panels.calls[-1] == ("1", 25 + latest)
        assert ("radius", "1", 10 + latest) in dock.calls
        assert ("dock", "1", 35 + latest, 10 + latest, True) in dock.calls
        assert len(theme.calls) == 1 and len(panels.calls) == 1
        assert dock.cleared and not window.preview_active

        theme, panels, dock = Theme(), Panels(), Dock()
        window.manager, window.panel_manager, window.dock_manager = theme, panels, dock
        window.update_panels()

        panel_started = threading.Event()
        panel_released = threading.Event()
        panel_apply = panels.apply

        def slow_panel(panel_id, value):
            panel_started.set()
            panel_released.wait(2)
            panel_apply(panel_id, value)

        panels.apply = slow_panel
        window.panel_size.set_value(47)
        deadline = time.monotonic() + 4
        while not panel_started.is_set() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert panel_started.is_set()
        window.panel_selector.set_active_id("2")
        window.panel_selector.set_active_id("1")
        assert window.panel_size.get_value() == 47
        panel_released.set()
        while (window.pending or window.inflight) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert panels.current["1"] == 47

        theme, panels, dock = Theme(), Panels(), Dock()
        window.manager, window.panel_manager, window.dock_manager = theme, panels, dock
        window.update_panels()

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
        while (window.pending or window.inflight or window.dock_timer) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert not window.pending and not window.inflight and not window.dock_timer
        assert set(panels.calls) == {("1", 45), ("2", 50)}, panels.calls
        assert ("radius", "1", 18) in dock.calls, dock.calls
        assert ("dock", "2", 70, 0, True) in dock.calls, dock.calls
        assert theme.calls and theme.calls[-1][1] == 50

        started.clear()
        released.clear()
        finished.clear()
        original_apply = theme.apply
        theme.apply = slow_apply
        window.opacity.set_value(51)
        deadline = time.monotonic() + 4
        while not started.is_set() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert started.is_set()
        window.panel_size.set_value(55)
        window.reset_all(None)
        assert window.reset_requested and not window.pending
        released.set()
        while (window.reset_requested or window.inflight or window.dock_timer) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert not window.reset_requested and not window.inflight and not window.dock_timer
        assert theme.current is None and panels.current == {"1": 40, "2": 40}
        assert not dock.panels and ("2", 55) not in panels.calls
        theme.apply = original_apply

        window.panel_size.set_value(50)
        deadline = time.monotonic() + 2
        while (window.pending or window.inflight) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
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
        uri_before_add = backgrounds.settings.picture_uri()
        outcomes = [GLib.Error.new_literal(Gtk.dialog_error_quark(), "dismissed", Gtk.DialogError.DISMISSED),
                    [Gio.File.new_for_path(str(source))]]
        opened = []

        def fake_open(dialog, parent, cancellable, callback):
            opened.append(dialog)
            callback(dialog, outcomes[len(opened) - 1])

        def fake_finish(dialog, result):
            if isinstance(result, GLib.Error):
                raise result
            return result

        def fake_folder(dialog, parent, cancellable, callback):
            callback(dialog, Gio.File.new_for_path(str(Path(home) / "pics")))

        with patch.object(Gtk.FileDialog, "open_multiple", fake_open), \
                patch.object(Gtk.FileDialog, "open_multiple_finish", fake_finish):
            window.background_add.emit("clicked")
            assert not backgrounds.images() and not window.error_text
            window.background_add.emit("clicked")
            assert len(opened) == 2 and opened[1].get_filters().get_n_items() == 1
        copy = window.background_list.get_selected_row().image_path
        assert copy.exists() and copy != source
        assert backgrounds.settings.picture_uri() == uri_before_add and not backups, "adding must not change the wallpaper"
        window.background_list.emit("row-activated", window.background_list.get_selected_row())
        assert not [w for w in Gtk.Window.get_toplevels() if isinstance(w, Gtk.MessageDialog)], "row click must not apply"
        assert window.last_folder_file.read_text() == str(Path(home))
        assert window.selected_preview.get_paintable() is not None
        pics = Path(home) / "pics"
        pics.mkdir()
        for name in ("a.png", "b.png"):
            (pics / name).write_bytes(source.read_bytes())
        (pics / "note.txt").write_text("x")
        with patch.object(Gtk.FileDialog, "select_folder", fake_folder), \
                patch.object(Gtk.FileDialog, "select_folder_finish", fake_finish):
            window.background_add_folder.emit("clicked")
        assert len(backgrounds.images()) == 3 and "2 Bilder hinzugefügt, 1 übersprungen" in window.status.get_text()
        assert window.last_folder_file.read_text() == str(pics)
        window.refresh_backgrounds(copy)
        assert window.background_list.get_selected_row().image_path == copy
        settings = backgrounds.settings
        settings.set_value("slideshow", True)
        old_uri = settings.picture_uri()

        def respond(response):
            windows = Gtk.Window.get_toplevels()
            dialogs = [windows.get_item(i) for i in range(windows.get_n_items())
                       if isinstance(windows.get_item(i), Gtk.MessageDialog)
                       and windows.get_item(i).get_transient_for() == window]
            assert len(dialogs) == 1
            dialogs[0].emit("response", response)

        window.background_apply.emit("clicked")
        respond(Gtk.ResponseType.NO)
        assert settings.picture_uri() == old_uri and settings.slideshow_enabled()
        window.background_apply.emit("clicked")
        respond(Gtk.ResponseType.YES)
        assert settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri()
        assert not settings.slideshow_enabled()
        window.reset_all(None)
        wait_for_idle()
        assert settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri(), "panel reset changed wallpaper"
        window.background_remove.emit("clicked")
        respond(Gtk.ResponseType.NO)
        assert copy.exists() and settings.picture_uri() == Gio.File.new_for_path(str(copy)).get_uri()
        window.background_remove.emit("clicked")
        respond(Gtk.ResponseType.YES)
        assert not copy.exists() and source.exists()
        assert settings.picture_uri() == "" and settings.picture_options() == "none"
        assert len(backups) == 2

        panels.current.update({"1": 45, "2": 50})
        panels.original.update({"1": 40, "2": 40})
        panels.blocked = "1"
        window.reset_all(None)
        wait_for_idle()
        assert panels.current == {"1": 45, "2": 40}
        assert "extern geändert" in window.status.get_text()

        def fail_apply(_color, _opacity):
            raise RuntimeError("Testfehler beim Anwenden")

        original_apply = theme.apply
        theme.apply = fail_apply
        window.opacity.set_value(44)
        window.close()
        deadline = time.monotonic() + 3
        while window.closing and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert window in app.get_windows() and window.root.get_sensitive()
        assert "Testfehler beim Anwenden" in window.status.get_text()
        theme.apply = original_apply

        started.clear()
        released.clear()
        finished.clear()
        theme.apply = slow_apply
        window.opacity.set_value(47)
        deadline = time.monotonic() + 4
        while not started.is_set() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        assert started.is_set()
        window.panel_size.set_value(43)
        window.radius.set_value(22)
        window.close()
        assert window.closing
        released.set()
        deadline = time.monotonic() + 2
        while window in app.get_windows() and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        assert window not in app.get_windows() and ("radius", "2", 22) in dock.calls
        assert panels.current["2"] == 43, "closing lost a pending edit"
        assert theme.current[1] == 47
        assert not window.background_signal_ids

        app.activate()
        window = app.props.active_window
        assert window is not None
        window.close()
        assert window not in app.get_windows() and not window.background_signal_ids
        print("GTK tabs, backgrounds, live updates, conflict-aware reset and close: OK")


if __name__ == "__main__":
    main()
