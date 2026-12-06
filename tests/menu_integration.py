"""Exercise real menu replacement in an isolated Cinnamon/Xephyr session."""

import json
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
        (home / ".config" / "autostart").mkdir(parents=True)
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
                manager = MenuManager(settings, state, lambda: None, home, home / "config",
                                      home / "data", [])

                def change_label(path, text):
                    contents = json.loads(path.read_text())
                    contents["menu-label"]["value"] = text
                    path.write_text(json.dumps(contents))
                    time.sleep(0.5)

                change_label(original, "Standard test label")
                manager.switch(panel_id, CLASSIC_MENU)
                classic_id = next(e.split(":")[4] for e in settings.get_enabled_applets()
                                  if e.split(":")[3] == CLASSIC_MENU)
                actor = ("imports.ui.main.AppletManager.get_object_for_uuid("
                         f"'{CLASSIC_MENU}', '{classic_id}')")
                assert "classic-menu-fredcw-applet" in evaluate(f"{actor}.actor.get_style_class_name()")
                evaluate(f"(() => {{ let m = {actor}.menu; m.open(false); return m.isOpen; }})()")
                assert evaluate(f"{actor}.menu.isOpen")
                evaluate(f"(() => {{ {actor}.menu.close(false); return true; }})()")
                dock = DockManager(settings, Panels(), home / "data", state, lambda: None)
                revision = dock.apply_groups(panel_id, {"menu": 33})
                status_path = state / "dock-status.json"
                wait_for(lambda: (status := json.loads(status_path.read_text()))["revision"] == revision
                         and not status["errors"], "classic menu group spacing")
                wait_for(lambda: "33px" in (evaluate(f"{actor}.actor.get_style()") or ""),
                         "classic menu margin")
                classic = config / CLASSIC_MENU / f"{classic_id}.json"
                wait_for(lambda: classic.exists(), "classic menu settings")
                change_label(classic, "Classic test label")
                manager.switch(panel_id, STANDARD_MENU)
                standard_id = next(e.split(":")[4] for e in settings.get_enabled_applets()
                                   if e.split(":")[3] == STANDARD_MENU)
                standard_actor = ("imports.ui.main.AppletManager.get_object_for_uuid("
                                  f"'{STANDARD_MENU}', '{standard_id}')")
                wait_for(lambda: "33px" in (evaluate(f"{standard_actor}.actor.get_style()") or ""),
                         "standard menu margin after switching back")
                restored = config / STANDARD_MENU / f"{standard_id}.json"
                assert json.loads(restored.read_text())["menu-label"]["value"] == "Standard test label"
                manager.switch(panel_id, CLASSIC_MENU)
                classic_id = next(e.split(":")[4] for e in settings.get_enabled_applets()
                                  if e.split(":")[3] == CLASSIC_MENU)
                classic_actor = ("imports.ui.main.AppletManager.get_object_for_uuid("
                                 f"'{CLASSIC_MENU}', '{classic_id}')")
                wait_for(lambda: "33px" in (evaluate(f"{classic_actor}.actor.get_style()") or ""),
                         "classic menu margin after switching again")
                restored = config / CLASSIC_MENU / f"{classic_id}.json"
                assert json.loads(restored.read_text())["menu-label"]["value"] == "Classic test label"
                print("Cinnamon menu switching and settings restoration: OK")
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
