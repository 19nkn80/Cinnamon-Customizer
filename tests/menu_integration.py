"""Exercise real menu replacement in an isolated Cinnamon/Xephyr session."""

import json
import ctypes
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

from gi.repository import Gio, GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cinnamon_customizer.menu import CLASSIC_MENU, STANDARD_MENU, MenuManager
from cinnamon_customizer.dock import DockManager
from cinnamon_customizer.system import CinnamonSettings


def wait_for(check, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (FileNotFoundError, json.JSONDecodeError, GLib.Error):
            pass
        time.sleep(0.1)
    raise RuntimeError(f"Timeout: {description}")


def main():
    if os.environ.get("GSETTINGS_BACKEND") != "memory":
        raise RuntimeError("Run only with GSETTINGS_BACKEND=memory")
    with tempfile.TemporaryDirectory(prefix="cinnamon-menu-test-") as temp:
        home = Path(temp)
        env = os.environ.copy()
        env.update(HOME=temp, XDG_CONFIG_HOME=str(home / "config"), XDG_DATA_HOME=str(home / "data"),
                   XDG_STATE_HOME=str(home / "state"), XDG_CACHE_HOME=str(home / "cache"),
                   NO_AT_BRIDGE="1", GIO_USE_VFS="local")
        legacy_data = os.environ.get("CINNAMON_CUSTOMIZER_TEST_LEGACY_DATA")
        if legacy_data:
            env["XDG_DATA_DIRS"] = legacy_data + ":/usr/local/share:/usr/share"
        (home / ".config" / "autostart").mkdir(parents=True)
        applications = home / "data" / "applications"
        applications.mkdir(parents=True)
        (applications / "customizer-test.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Customizer Test Application\n"
            f"Exec=/usr/bin/touch {home / 'launched'}\nCategories=Utility;\n")
        (applications / "customizer-long.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Graphics Application With An Exceptionally "
            "Long Name That Must Not Resize The Menu Window\n"
            "Exec=/usr/bin/true\nCategories=Graphics;\n")
        xephyr = subprocess.Popen(["Xephyr", "-screen", "1024x768", "-noreset", "-displayfd", "1",
                                   "-nolisten", "tcp"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True)
        cinnamon = None
        with (home / "cinnamon.log").open("w+") as log:
            try:
                if not select.select([xephyr.stdout], [], [], 10)[0]:
                    raise RuntimeError("Xephyr did not start")
                env["DISPLAY"] = ":" + xephyr.stdout.readline().strip()
                cinnamon = subprocess.Popen(["cinnamon", "--sm-disable", "--x11"], env=env,
                                             stdout=log, stderr=log)
                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

                def call(method, params=None, result=None):
                    return bus.call_sync("org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", method, params,
                                         GLib.VariantType.new(result) if result else None,
                                         Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()

                def evaluate(code):
                    success, value = call("Eval", GLib.Variant("(s)", (code,)), "(bs)")
                    if not success:
                        raise RuntimeError(f"Eval failed: {value}")
                    return json.loads(value)

                wait_for(lambda: call("GetRunState", result="(i)")[0] == 2, "Cinnamon startup")
                if os.environ.get("CINNAMON_CUSTOMIZER_TEST_THEME"):
                    theme = json.dumps(os.environ["CINNAMON_CUSTOMIZER_TEST_THEME"])
                    evaluate(f"new imports.gi.Gio.Settings({{schema_id: 'org.cinnamon.theme'}}).set_string('name', {theme})")

                class SettingsProxy:
                    def get_panels(self):
                        return evaluate("global.settings.get_strv('panels-enabled')")

                    def get_enabled_applets(self):
                        return evaluate("global.settings.get_strv('enabled-applets')")

                    def set_enabled_applets(self, applets):
                        evaluate(f"global.settings.set_strv('enabled-applets', {json.dumps(applets)})")

                    def allocate_applet_id(self):
                        return str(evaluate("(() => { let n = global.settings.get_int('next-applet-id'); "
                                            "global.settings.set_int('next-applet-id', n + 1); return n; })()"))

                    def cinnamon_version(self):
                        return evaluate("imports.misc.config.PACKAGE_VERSION")

                    def get_enabled_extensions(self):
                        return evaluate("global.settings.get_strv('enabled-extensions')")

                    def set_enabled_extensions(self, values):
                        evaluate(f"global.settings.set_strv('enabled-extensions', {json.dumps(values)})")

                    def get_panels_autohide(self):
                        return evaluate("global.settings.get_strv('panels-autohide')")

                    def reload_extension(self, extension_id):
                        call("ReloadXlet", GLib.Variant("(ss)", (extension_id, "EXTENSION")), "()")

                    def wait_for_menu(self, *args):
                        return CinnamonSettings.wait_for_menu(self, *args)

                class Panels:
                    def panels(self):
                        entries = settings.get_panels()
                        return [(parts[0], int(parts[1]), parts[2])
                                for parts in (entry.split(":") for entry in entries)]

                settings = SettingsProxy()
                entries = settings.get_enabled_applets()
                menu = next(e.split(":") for e in entries if e.split(":")[3] == STANDARD_MENU)
                panel_id = menu[0][5:]
                config = home / "config" / "cinnamon" / "spices"
                original = config / STANDARD_MENU / f"{menu[4]}.json"
                wait_for(lambda: original.exists(), "standard menu settings")
                state = home / "state" / "cinnamon-customizer"
                dock = DockManager(settings, Panels(), home / "data", state, lambda: None)
                manager = MenuManager(settings, state, lambda: None, home, home / "config", dock)

                contents = json.loads(original.read_text())
                contents["menu-label"]["value"] = "Standard test label"
                original.write_text(json.dumps(contents))
                time.sleep(0.5)
                if legacy_data:
                    manager.replace_legacy(panel_id, CLASSIC_MENU)
                    legacy_id = next(e.split(":")[4] for e in settings.get_enabled_applets()
                                     if e.split(":")[3] == CLASSIC_MENU)
                    legacy = config / CLASSIC_MENU / f"{legacy_id}.json"
                    wait_for(lambda: legacy.exists(), "legacy menu settings")
                    legacy_contents = json.loads(legacy.read_text())
                    legacy_contents["menu-label"]["value"] = "Classic test label"
                    legacy.write_text(json.dumps(legacy_contents))
                    time.sleep(0.5)
                    manager.switch(panel_id, CLASSIC_MENU)
                    saved = manager.state()[panel_id]["configs"][CLASSIC_MENU][0]
                    assert json.loads(saved)["menu-label"]["value"] == "Classic test label"
                    menu = next(e.split(":") for e in settings.get_enabled_applets()
                                if e.split(":")[3] == STANDARD_MENU)
                    original = config / STANDARD_MENU / f"{menu[4]}.json"
                    assert json.loads(original.read_text())["menu-label"]["value"] == "Standard test label"
                    manager.switch(panel_id, STANDARD_MENU)
                    entries = settings.get_enabled_applets()
                manager.switch(panel_id, CLASSIC_MENU)
                standard_actor = ("imports.ui.main.AppletManager.get_object_for_uuid("
                                  f"'{STANDARD_MENU}', '{menu[4]}')")
                assert settings.get_enabled_applets() == entries
                revision = dock.apply(panel_id, 60, 0, True)
                status_path = state / "dock-status.json"
                wait_for(lambda: (status := json.loads(status_path.read_text()))["revision"] == revision
                         and not status["errors"], "centered panel geometry")
                evaluate("global.settings.set_strv('favorite-apps', Array(5).fill('customizer-test.desktop'))")
                evaluate(f"(() => {{ {standard_actor}.on_applet_clicked(null); return true; }})()")
                popup = ("imports.ui.main.uiGroup.get_children().find("
                         "a=>a.get_name()==='cinnamon-customizer-classic-menu')")
                wait_for(lambda: evaluate(f"!!{popup} && {popup}.mapped"), "built-in classic menu")
                time.sleep(0.6)
                bounds = evaluate(f"(() => {{ let a={popup}; let m=imports.ui.main.layoutManager.findMonitorForActor("
                                  f"{standard_actor}.actor); return [...a.get_transformed_position(), "
                                  "...a.get_transformed_size(), m.x, m.y, m.width, m.height]; })()")
                x, y, width, height, mx, my, mw, mh = bounds
                assert x >= mx and y >= my and x + width <= mx + mw and y + height <= my + mh, bounds
                body = f"{popup}._delegate.box.get_children()[1]"
                main_box = f"{body}.get_children()[2]"
                columns = f"{main_box}.get_children()[1]"
                app_scroll = f"{columns}.get_children()[2]"
                apps = (f"{app_scroll}.get_children()"
                        ".find(a=>a.get_name()==='cinnamon-customizer-applications')")
                assert evaluate(f"{apps}.get_n_children()") > 0
                sidebar = f"{body}.get_children()[0]"
                favorites = (f"{sidebar}.get_children()[0].get_children()"
                             ".find(a=>a.get_name()==='cinnamon-customizer-favorites')")
                assert evaluate(f"{sidebar}.get_n_children()") == 4
                assert evaluate(f"{favorites}.get_n_children()") == 5
                assert evaluate(f"{favorites}.get_children()[0].get_child().get_n_children()") == 1
                assert evaluate(f"Math.abs({favorites}.get_children()[0].get_child().get_transformed_position()[0] "
                                f"- {sidebar}.get_last_child().get_child().get_transformed_position()[0])") < 3
                def icon_alignment():
                    return evaluate(f"(() => {{ let a={standard_actor}._applet_icon; "
                                    f"let b={sidebar}.get_last_child().get_child(); "
                                    "return (a.get_transformed_position()[0] + a.get_transformed_size()[0] / 2) - "
                                    "(b.get_transformed_position()[0] + b.get_transformed_size()[0] / 2); })()")

                assert abs(icon_alignment()) <= 2, ("menu icon alignment", icon_alignment())
                revision = dock.apply(panel_id, 100, 0, True)
                wait_for(lambda: (status := json.loads(status_path.read_text()))["revision"] == revision
                         and not status["errors"], "full-width panel geometry")
                wait_for(lambda: round(evaluate(f"{popup}.get_transformed_position()[0]")) == 0,
                         "menu clamped at left edge")
                revision = dock.apply(panel_id, 60, 0, True)
                wait_for(lambda: (status := json.loads(status_path.read_text()))["revision"] == revision
                         and not status["errors"], "restored centered panel geometry")
                wait_for(lambda: abs(icon_alignment()) <= 2, "alignment after moving panel")
                assert evaluate(f"{popup}.mapped"), "menu closed after moving panel"
                categories = (f"{columns}.get_children()[0].get_children()"
                              ".find(a=>a.get_name()==='cinnamon-customizer-categories')")
                entry = f"{main_box}.get_children()[0]"
                labels = evaluate(f"{categories}.get_children().map(a=>a.get_accessible_name())")
                assert labels[0] == "Alle Anwendungen"
                assert labels[-2:] == ["Orte", "Kürzlich verwendete Dateien"]
                assert len(labels) >= 5
                initial_size = evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")
                def layout_geometry():
                    return evaluate(f"(() => {{ let actors = [{body}.get_children()[0], {main_box}, "
                                    f"{columns}, {columns}.get_children()[0], {app_scroll}]; "
                                    "return actors.map(a => [...a.get_transformed_position(), "
                                    "...a.get_transformed_size()].map(Math.round)); })()")

                initial_layout = layout_geometry()
                assert initial_layout[-1][2] >= 150, ("Anwendungsspalte zu schmal", initial_layout)
                assert initial_layout[0][2] <= 110, ("Favoritenspalte zu breit", initial_layout)
                assert not evaluate(f"{sidebar}.needs_expand(imports.gi.Clutter.Orientation.HORIZONTAL)")
                assert not evaluate(f"{columns}.get_children()[0].needs_expand(imports.gi.Clutter.Orientation.HORIZONTAL)")
                for index in range(len(labels)):
                    evaluate(f"(() => {{ {categories}.get_children()[{index}].emit('clicked', 1); return true; }})()")
                    time.sleep(.15)
                    size = evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")
                    assert size == initial_size, (labels[index], initial_size, size)
                    assert layout_geometry() == initial_layout, (labels[index], initial_layout, layout_geometry())
                evaluate(f"(() => {{ {entry}.set_text('no-such-application-xyz'); return true; }})()")
                wait_for(lambda: evaluate(f"{apps}.get_n_children()") == 0, "empty search results")
                time.sleep(.15)
                assert layout_geometry() == initial_layout, ("empty search", initial_layout, layout_geometry())
                evaluate(f"(() => {{ {entry}.set_text(''); return true; }})()")
                evaluate(f"(() => {{ {apps}.add_child(new imports.gi.St.Label("
                         "{text: 'Langer Eintrag', style: 'min-width: 900px; min-height: 1200px;'})); return true; })()")
                time.sleep(.2)
                assert layout_geometry() == initial_layout, ("large content", initial_layout, layout_geometry())
                adjustment = f"{app_scroll}.get_vscroll_bar().get_adjustment()"
                assert evaluate(f"{adjustment}.upper > {adjustment}.page_size")
                evaluate(f"(() => {{ {adjustment}.set_value({adjustment}.upper - {adjustment}.page_size); return true; }})()")
                assert evaluate(f"{adjustment}.value") > 0
                evaluate(f"(() => {{ {adjustment}.set_value(0); return true; }})()")
                evaluate(f"(() => {{ {apps}.get_last_child().destroy(); return true; }})()")
                evaluate(f"(() => {{ {categories}.get_children()[0].emit('clicked', 1); return true; }})()")
                manager.set_size(panel_id, 720, 600)
                time.sleep(.5)
                assert [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [720, 600], \
                    evaluate(f"[...{popup}.get_transformed_size(), ...{popup}.get_preferred_size()]")
                assert manager.size(panel_id) == (720, 600)
                resized = evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")
                resized_layout = layout_geometry()
                assert resized_layout[0][2] == initial_layout[0][2], (initial_layout, resized_layout)
                assert resized_layout[-1][2] >= initial_layout[-1][2] + 90, (initial_layout, resized_layout)
                for index in range(len(labels)):
                    evaluate(f"(() => {{ {categories}.get_children()[{index}].emit('clicked', 1); return true; }})()")
                    time.sleep(.1)
                    assert evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]") == resized
                    assert layout_geometry() == resized_layout, labels[index]
                evaluate(f"(() => {{ {categories}.get_children()[0].emit('clicked', 1); return true; }})()")
                handle = f"{popup}._delegate.box.get_children()[0]"
                assert evaluate(f"{handle}.get_name()") == "cinnamon-customizer-menu-resize"
                def drag_handle(handle, dx, dy):
                    hx, hy, hw, hh = evaluate(
                        f"[...{handle}.get_transformed_position(), ...{handle}.get_transformed_size()]")
                    xlib = ctypes.CDLL("libX11.so.6")
                    xtest = ctypes.CDLL("libXtst.so.6")
                    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
                    xlib.XOpenDisplay.restype = ctypes.c_void_p
                    xlib.XFlush.argtypes = [ctypes.c_void_p]
                    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
                    xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                                           ctypes.c_int, ctypes.c_ulong]
                    xtest.XTestFakeButtonEvent.argtypes = [
                        ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
                    display = xlib.XOpenDisplay(env["DISPLAY"].encode())
                    assert display
                    try:
                        px, py = round(hx + hw / 2), round(hy + hh / 2)
                        xtest.XTestFakeMotionEvent(display, -1, px, py, 0)
                        xlib.XFlush(display)
                        time.sleep(.2)
                        xtest.XTestFakeButtonEvent(display, 1, 1, 0)
                        xlib.XFlush(display)
                        time.sleep(.2)
                        xtest.XTestFakeMotionEvent(display, -1, px + dx, py + dy, 0)
                        xlib.XFlush(display)
                        time.sleep(.2)
                        xtest.XTestFakeButtonEvent(display, 1, 0, 0)
                        xlib.XFlush(display)
                        time.sleep(.2)
                    finally:
                        xlib.XCloseDisplay(display)

                drag_handle(handle, 60, -40)
                assert manager.size(panel_id) == (780, 640), (
                    manager.size(panel_id), evaluate(f"[...{handle}.get_transformed_position(), ...{handle}.get_transformed_size()]"))
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [780, 640],
                         "dragged popup allocation")
                manager.set_size(panel_id, 505, 539)
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [505, 539],
                         "intermediate menu size")
                time.sleep(.2)
                intermediate = layout_geometry()
                assert intermediate[0][2] <= 110 and intermediate[-1][2] >= 110, intermediate
                evaluate(f"(() => {{ {entry}.set_text('Customizer Test Application'); return true; }})()")
                wait_for(lambda: evaluate(f"{apps}.get_n_children()") == 1, "find visible test application")
                time.sleep(.2)
                visible_text = evaluate(f"(() => {{ let scroll={app_scroll}, "
                                        f"label={apps}.get_children()[0].get_child().get_last_child(); "
                                        "return Math.min(label.get_transformed_position()[0] + label.get_transformed_size()[0], "
                                        "scroll.get_transformed_position()[0] + scroll.get_transformed_size()[0]) "
                                        "- Math.max(label.get_transformed_position()[0], scroll.get_transformed_position()[0]); })()")
                assert visible_text >= 50, ("Anwendungsname nicht sichtbar", visible_text)
                evaluate(f"(() => {{ {entry}.set_text(''); return true; }})()")
                manager.set_size(panel_id, 440, 300)
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [440, 300],
                         "minimum menu size")
                time.sleep(.5)
                small = [round(v) for v in evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")]
                small_layout = layout_geometry()
                assert small_layout[-1][2] >= 50, ("Anwendungsspalte bei Mindestgröße zu schmal", small_layout)
                for index in range(len(labels)):
                    evaluate(f"(() => {{ {categories}.get_children()[{index}].emit('clicked', 1); return true; }})()")
                    time.sleep(.1)
                    actual = [round(v) for v in evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")]
                    assert actual == small, (labels[index], small, actual)
                    assert layout_geometry() == small_layout, labels[index]
                manager.set_size(panel_id, 780, 640)
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [780, 640],
                         "menu size before column drag")
                evaluate(f"(() => {{ {categories}.get_children()[0].emit('clicked', 1); return true; }})()")
                assert evaluate(f"{entry}.get_name()") == "menu-search-entry"
                assert evaluate(f"{entry}.get_transformed_position()[0]") > evaluate(
                    f"{sidebar}.get_transformed_position()[0] + {sidebar}.get_transformed_size()[0]")
                assert evaluate(f"{apps}.get_children()[0].get_child().get_transformed_position()[0] "
                                f"- {apps}.get_children()[0].get_transformed_position()[0]") < 20
                screenshot = os.environ.get("CINNAMON_CUSTOMIZER_TEST_SCREENSHOT")
                if screenshot:
                    subprocess.run([
                        sys.executable, "-c",
                        "import gi,sys; gi.require_version('Gdk','3.0'); "
                        "from gi.repository import Gdk; "
                        "w=Gdk.get_default_root_window(); "
                        "Gdk.pixbuf_get_from_window(w,0,0,w.get_width(),w.get_height()).savev(sys.argv[1],'png',[],[])",
                        screenshot,
                    ], env=env, check=True)
                sidebar_handle = f"{body}.get_children()[1]"
                category_handle = f"{columns}.get_children()[1]"
                assert evaluate(f"{sidebar_handle}.get_name()") == "cinnamon-customizer-column-sidebar"
                assert evaluate(f"{category_handle}.get_name()") == "cinnamon-customizer-column-categories"
                assert evaluate(f"{handle}.get_label()") is None
                before_columns = layout_geometry()
                before_popup = evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")
                column_file = state / "menu-columns.json"
                column_file.write_text(json.dumps({"panels": {"2": {"sidebar": 80, "categories": 160}}}))
                assert evaluate(f"{popup}.mapped"), "menu closed before column resize"
                drag_handle(sidebar_handle, 35, 0)
                wait_for(lambda: layout_geometry()[0][2] == before_columns[0][2] + 35,
                         "resized favorites column")
                drag_handle(category_handle, 45, 0)
                saved_columns = {"sidebar": 95, "categories": 235}
                wait_for(lambda: json.loads(column_file.read_text())["panels"].get(panel_id) == saved_columns,
                         "saved column widths")
                assert json.loads(column_file.read_text())["panels"]["2"] == {"sidebar": 80, "categories": 160}
                after_columns = layout_geometry()
                assert abs(icon_alignment()) <= 2, ("alignment after column resize", icon_alignment())
                assert after_columns[0][2] == before_columns[0][2] + 35, (before_columns, after_columns)
                assert after_columns[-2][2] == before_columns[-2][2] + 45, (before_columns, after_columns)
                assert after_columns[-1][2] == before_columns[-1][2] - 80, (before_columns, after_columns)
                assert evaluate(f"[...{popup}.get_transformed_position(), ...{popup}.get_transformed_size()]")[1:] == before_popup[1:]
                for index in range(len(labels)):
                    evaluate(f"(() => {{ {categories}.get_children()[{index}].emit('clicked', 1); return true; }})()")
                    time.sleep(.1)
                    assert layout_geometry() == after_columns, labels[index]
                drag_handle(category_handle, 350, 0)
                limited = wait_for(lambda: (value := json.loads(column_file.read_text())["panels"][panel_id]
                                             ["categories"]) > 235 and value,
                                   "category width limit")
                assert limited <= 500 and layout_geometry()[-1][2] >= 75, (limited, layout_geometry())
                drag_handle(category_handle, 235 - limited, 0)
                wait_for(lambda: json.loads(column_file.read_text())["panels"][panel_id] == saved_columns,
                         "restored dragged column width")
                wait_for(lambda: layout_geometry() == after_columns, "restored dragged columns")
                manager.set_size(panel_id, 440, 300)
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [440, 300],
                         "menu with constrained columns")
                time.sleep(.2)
                assert layout_geometry()[-1][2] >= 75, layout_geometry()
                assert json.loads(column_file.read_text())["panels"][panel_id] == saved_columns
                manager.set_size(panel_id, 780, 640)
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [780, 640],
                         "restored menu size and columns")
                wait_for(lambda: layout_geometry() == after_columns, "restored column widths")
                evaluate(f"(() => {{ {popup}._delegate.close(false); "
                         "global.settings.set_strv('favorite-apps', Array(30).fill('customizer-test.desktop')); "
                         f"{standard_actor}.openMenu(); return true; }})()")
                wait_for(lambda: evaluate(f"!!{popup} && {popup}.mapped"), "menu with many favorites")
                time.sleep(0.6)
                assert evaluate(f"{favorites}.get_n_children()") == 30
                assert evaluate(f"{sidebar}.get_children()[0].get_vscroll_bar().get_adjustment().upper "
                                f"> {sidebar}.get_children()[0].get_vscroll_bar().get_adjustment().page_size")
                assert evaluate(f"(() => {{ let p={popup}; let b={sidebar}.get_last_child(); "
                                "return b.get_transformed_position()[1] + b.get_transformed_size()[1] "
                                "<= p.get_transformed_position()[1] + p.get_transformed_size()[1]; })()")
                evaluate(f"(() => {{ let b={categories}.get_children().find(a => "
                         "a.get_accessible_name() === 'Zubehör' || a.get_accessible_name() === 'Accessories'); "
                         "if (!b) throw new Error('Zubehör fehlt'); b.emit('clicked', 1); return true; })()")
                assert evaluate(f"{apps}.get_children().some(a => "
                                "a.get_child().get_children().some(c => c.text === 'Customizer Test Application'))")
                evaluate(f"(() => {{ let b={categories}.get_children().find(a => "
                         "a.get_accessible_name() === 'Orte'); b.emit('clicked', 1); return true; })()")
                assert evaluate(f"{apps}.get_n_children()") > 0
                evaluate(f"(() => {{ let b={categories}.get_children().find(a => "
                         "a.get_accessible_name() === 'Kürzlich verwendete Dateien'); "
                         "b.emit('clicked', 1); return true; })()")
                assert evaluate(f"{apps}.get_n_children()") > 0
                evaluate("new imports.gi.Gio.Settings({schema_id:'org.cinnamon.desktop.privacy'})."
                         "set_boolean('remember-recent-files', false)")
                evaluate(f"(() => {{ {categories}.get_children()[0].emit('clicked', 1); "
                         f"{categories}.get_last_child().emit('clicked', 1); return true; }})()")
                assert evaluate(f"{apps}.get_children()[0].text") == "Keine zuletzt verwendeten Dateien"
                evaluate(f"(() => {{ {entry}.set_text('no-such-application-xyz'); return true; }})()")
                wait_for(lambda: evaluate(f"{apps}.get_n_children()") == 0, "search filtering")
                evaluate(f"(() => {{ {entry}.set_text(''); return true; }})()")
                wait_for(lambda: evaluate(f"{apps}.get_n_children()") > 0, "search reset")
                evaluate(f"(() => {{ {entry}.set_text('Customizer Test Application'); return true; }})()")
                wait_for(lambda: evaluate(f"{apps}.get_n_children()") == 1, "find test application")
                evaluate(f"(() => {{ {entry}.clutter_text.emit('activate'); return true; }})()")
                wait_for(lambda: (home / "launched").exists(), "application launch")
                revision = dock.apply_groups(panel_id, {"menu": 33})
                status_path = state / "dock-status.json"
                wait_for(lambda: (status := json.loads(status_path.read_text()))["revision"] == revision
                         and not status["errors"], "classic menu group spacing")
                wait_for(lambda: "33px" in (evaluate(f"{standard_actor}.actor.get_style()") or ""),
                         "classic menu margin")
                manager.switch(panel_id, STANDARD_MENU)
                assert json.loads(original.read_text())["menu-label"]["value"] == "Standard test label"
                assert settings.get_enabled_applets() == entries
                evaluate(f"(() => {{ {standard_actor}.on_applet_clicked(null); return true; }})()")
                wait_for(lambda: evaluate(f"{standard_actor}.menu.isOpen"), "standard menu restored")
                evaluate(f"(() => {{ {standard_actor}.menu.close(false); return true; }})()")
                manager.switch(panel_id, CLASSIC_MENU)
                evaluate(f"(() => {{ {standard_actor}.on_applet_clicked(null); return true; }})()")
                wait_for(lambda: evaluate(f"!!{popup} && {popup}.mapped"), "classic menu reopened")
                settings.reload_extension("panel-dock@cinnamon-customizer.local")
                wait_for(lambda: evaluate(f"!!{popup}"), "classic menu after extension reload")
                evaluate(f"(() => {{ {standard_actor}.openMenu(); return true; }})()")
                wait_for(lambda: evaluate(f"{popup}.mapped"), "reloaded classic menu opened")
                wait_for(lambda: [round(v) for v in evaluate(f"{popup}.get_transformed_size()")] == [780, 640],
                         "menu size after reload")
                wait_for(lambda: [item[2:] for item in layout_geometry()] ==
                         [item[2:] for item in after_columns], "column widths after extension reload")
                wait_for(lambda: abs(icon_alignment()) <= 2, "alignment after extension reload")
                evaluate(f"(() => {{ {popup}._delegate.close(false); "
                         f"global.settings.set_strv('panels-enabled', ['{panel_id}:0:top']); return true; }})()")
                wait_for(lambda: evaluate(f"!!{standard_actor} && {standard_actor}._orientation === imports.gi.St.Side.TOP"),
                         "top panel orientation")
                wait_for(lambda: evaluate(f"!!{popup}"), "top panel menu")
                evaluate(f"(() => {{ {standard_actor}.openMenu(); return true; }})()")
                wait_for(lambda: evaluate(f"{popup}.mapped"), "top panel menu opened")
                time.sleep(.5)
                sidebar = f"{popup}._delegate.box.get_children()[0].get_children()[0]"
                assert abs(icon_alignment()) <= 2, ("top panel icon alignment", icon_alignment())
                top_handle = f"{popup}._delegate.box.get_last_child()"
                assert evaluate(f"{top_handle}.get_name()") == "cinnamon-customizer-menu-resize"
                drag_handle(top_handle, 30, 25)
                wait_for(lambda: manager.size(panel_id) == (810, 665), "top panel drag size")
                second_id = settings.allocate_applet_id()
                settings.set_enabled_applets(settings.get_enabled_applets() +
                                             [f"panel2:right:0:{STANDARD_MENU}:{second_id}"])
                evaluate(f"global.settings.set_strv('panels-enabled', ['{panel_id}:0:top', '2:0:bottom'])")
                second_actor = ("imports.ui.main.AppletManager.get_object_for_uuid("
                                f"'{STANDARD_MENU}', '{second_id}')")
                wait_for(lambda: evaluate(f"!!{second_actor}"), "second panel menu")
                manager.switch("2", CLASSIC_MENU)
                second_popup = ("imports.ui.main.uiGroup.get_children().find(a => "
                                "a.get_name()==='cinnamon-customizer-classic-menu' && "
                                f"a._delegate.sourceActor==={second_actor}.actor)")
                wait_for(lambda: evaluate(f"!!{second_popup}"), "second classic menu")
                evaluate(f"(() => {{ {second_actor}.openMenu(); return true; }})()")
                wait_for(lambda: evaluate(f"{second_popup}.mapped"), "second classic menu opened")
                wait_for(lambda: evaluate(f"(() => {{ let p={second_popup}, "
                                          f"m=imports.ui.main.layoutManager.findMonitorForActor({second_actor}.actor); "
                                          "return Math.abs(p.get_transformed_position()[0] + "
                                          "p.get_transformed_size()[0] - m.x - m.width) <= 2; })()"),
                         "menu clamped at right edge")
                second_body = f"{second_popup}._delegate.box.get_children()[1]"
                second_categories = f"{second_body}.get_children()[2].get_children()[1].get_children()[0]"
                wait_for(lambda: [round(v) for v in evaluate(
                    f"[{second_body}.get_children()[0].get_transformed_size()[0], "
                    f"{second_categories}.get_transformed_size()[0]]")] == [102, 160],
                    "second panel's own column widths")
                print("Built-in classic menu, search and switch: OK")
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                for process in (cinnamon, xephyr):
                    if process is not None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()


if __name__ == "__main__":
    main()
