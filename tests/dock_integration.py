"""Run inside dbus-run-session with GSETTINGS_BACKEND=memory and an X11 display."""

import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cinnamon_customizer.dock import DockManager

UUID = "panel-dock@cinnamon-customizer.local"


def wait_for(check, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (GLib.Error, FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Timeout: {description}")


def main():
    if os.environ.get("GSETTINGS_BACKEND") != "memory":
        raise RuntimeError("Run only with GSETTINGS_BACKEND=memory")
    with tempfile.TemporaryDirectory(prefix="cinnamon-dock-test-") as tmp:
        home = Path(tmp)
        env = os.environ.copy()
        env.update(
            HOME=tmp, XDG_CONFIG_HOME=str(home / "config"), XDG_DATA_HOME=str(home / "data"),
            XDG_STATE_HOME=str(home / "state"), XDG_CACHE_HOME=str(home / "cache"),
            NO_AT_BRIDGE="1", GIO_USE_VFS="local",
        )
        state = home / "state" / "cinnamon-customizer"
        state.mkdir(parents=True)
        status_file = state / "dock-status.json"
        (home / ".config" / "autostart").mkdir(parents=True)
        xephyr = subprocess.Popen(
            ["Xephyr", "-screen", "1024x768", "-noreset", "-displayfd", "1", "-nolisten", "tcp"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        cinnamon = None
        log_path = home / "cinnamon.log"
        with log_path.open("w+") as log:
            try:
                if not select.select([xephyr.stdout], [], [], 10)[0]:
                    raise RuntimeError("Xephyr did not start")
                display = xephyr.stdout.readline().strip()
                if not display:
                    raise RuntimeError("Xephyr startup failed")
                env["DISPLAY"] = ":" + display
                cinnamon = subprocess.Popen(
                    ["cinnamon", "--sm-disable", "--x11"], env=env,
                    stdout=log, stderr=log,
                )
                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

                def call(method, params=None, result=None):
                    return bus.call_sync(
                        "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", method, params,
                        GLib.VariantType.new(result) if result else None,
                        Gio.DBusCallFlags.NO_AUTO_START, 1000, None,
                    ).unpack()

                def evaluate(code):
                    success, value = call("Eval", GLib.Variant("(s)", (code,)), "(bs)")
                    if not success:
                        raise RuntimeError(f"Eval failed: {value}")
                    return json.loads(value) if value else None

                wait_for(lambda: call("GetRunState", result="(i)")[0] == 2, "Cinnamon startup")

                class SettingsProxy:
                    def cinnamon_version(self):
                        return evaluate("imports.misc.config.PACKAGE_VERSION")

                    def get_enabled_extensions(self):
                        return evaluate("global.settings.get_strv('enabled-extensions')")

                    def get_panels_autohide(self):
                        return evaluate("global.settings.get_strv('panels-autohide')")

                    def set_enabled_extensions(self, values):
                        evaluate(f"global.settings.set_strv('enabled-extensions', {json.dumps(values)})")

                    def reload_extension(self, extension_id):
                        call("ReloadXlet", GLib.Variant("(ss)", (extension_id, "EXTENSION")), "()")

                class PanelsProxy:
                    def panels(self):
                        entries = evaluate("global.settings.get_strv('panels-enabled')")
                        return [(parts[0], int(parts[1]), parts[2])
                                for parts in (entry.split(":") for entry in entries)]

                manager = DockManager(SettingsProxy(), PanelsProxy(), home / "data", state, lambda: None)
                evaluate("global.__originalMenuPosition = imports.ui.popupMenu.PopupMenu.prototype._calculatePosition")
                manager.preview({"panels": {"1": {"radius": 12}}})
                assert not manager.config_file.exists(), "first preview created a saved layout"
                manager.clear_preview()
                revision = manager.apply("1", 60, 15, True)
                wait_for(lambda: UUID in call(
                    "GetRunningXletUUIDs", GLib.Variant("(s)", ("extension",)), "(as)"
                )[0], "extension load")

                def status(revision):
                    value = json.loads(status_file.read_text())
                    return value if value.get("revision") == revision else None

                def geometry(panel_id=1):
                    return evaluate("""(() => {
                        let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === %d);
                        let m = global.display.get_monitor_geometry(p.monitorIndex);
                        let w = global.workspace_manager.get_workspace_by_index(0).get_work_area_for_monitor(p.monitorIndex);
                        return {x:p.actor.x, y:p.actor.y, width:p.actor.width, height:p.actor.height,
                                position:p.panelPosition,
                                monitor:{x:m.x,y:m.y,width:m.width,height:m.height},
                                work:{x:w.x,y:w.y,width:w.width,height:w.height}};
                    })()""" % panel_id)

                def check_menu(panel_id, applet=False):
                    menu = ("p._leftBox.get_children().find(a => a._applet)"
                            "._applet._applet_context_menu" if applet else "p._context_menu")
                    evaluate("""(() => {
                        let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === %d);
                        let menu = %s;
                        if (!%s) menu.shiftToPosition(p.panelPosition < 2
                            ? p.actor.x + p.actor.width / 2 : p.actor.y + p.actor.height / 2);
                        menu.open(false);
                    })()""" % (panel_id, menu, str(applet).lower()))
                    try:
                        def menu_geometry():
                            return evaluate("""(() => {
                                let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === %d);
                                let a = (%s).actor;
                                let [x, y] = a.get_transformed_position();
                                let [width, height] = a.get_transformed_size();
                                return {x, y, width, height, visible: a.mapped, localX: a.x, localY: a.y};
                            })()""" % (panel_id, menu))
                        m = wait_for(lambda: (lambda m: m if m["visible"] and m["height"] > 0
                            and abs(m["x"] - m["localX"]) < 1 and abs(m["y"] - m["localY"]) < 1 else None)(
                            menu_geometry()), "panel context menu")
                        p = geometry(panel_id)
                        if p["position"] == 0:
                            assert m["y"] >= p["y"] + p["height"], (p, m)
                        elif p["position"] == 1:
                            assert m["y"] + m["height"] <= p["y"], (p, m)
                        elif p["position"] == 2:
                            assert m["x"] >= p["x"] + p["width"], (p, m)
                        else:
                            assert m["x"] + m["width"] <= p["x"], (p, m)
                    finally:
                        evaluate("""(() => {
                            let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === %d);
                            (%s).close(false);
                        })()""" % (panel_id, menu))

                def check_drop_target(actor_code):
                    def pick():
                        return evaluate("""(() => {
                            let box = %s;
                            if (!box || !box.mapped || !box.width || !box.height) return false;
                            let [x, y] = box.get_transformed_position();
                            let [w, h] = box.get_transformed_size();
                            let target = global.stage.get_actor_at_pos(imports.gi.Clutter.PickMode.ALL,
                                x + w / 2, y + h / 2);
                            while (target && target !== box) target = target.get_parent();
                            return target === box;
                        })()""" % actor_code)
                    wait_for(pick, "panel drop target is reachable", timeout=5)

                def check_rendered_corners(panel_id, inject_edges=True):
                    evaluate("""(() => {
                        let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === %d);
                        let St = imports.gi.St;
                        let background = new St.Widget({style: 'background-color: rgb(0, 255, 0);',
                            x: 0, y: 0, width: global.screen_width, height: global.screen_height});
                        let parent = p.actor.get_parent();
                        parent.insert_child_below(background, p.actor);
                        global.__dockTestActors = [background];
                        if (%s) {
                            let horizontal = p.panelPosition === 0 || p.panelPosition === 1;
                            let edge = () => new St.Widget({style: 'background-color: rgb(0, 0, 255);',
                                width: horizontal ? 10 : p.actor.width, height: horizontal ? p.actor.height : 10});
                            let first = edge(), last = edge();
                            p._leftBox.insert_child_at_index(first, 0);
                            p._rightBox.add_child(last);
                            global.__dockTestActors.push(first, last);
                        }
                    })()""" % (panel_id, str(inject_edges).lower()))
                    try:
                        time.sleep(1)
                        g = geometry(panel_id)
                        image = home / "corners.png"
                        image.unlink(missing_ok=True)
                        call("ScreenshotArea", GLib.Variant("(biiiibs)", (
                            False, g["x"], g["y"], g["width"], g["height"], False, str(image)
                        )), "()")
                        pixbuf = wait_for(lambda: GdkPixbuf.Pixbuf.new_from_file(str(image)),
                                          "panel screenshot")
                        pixels = pixbuf.get_pixels()
                        stride, channels = pixbuf.get_rowstride(), pixbuf.get_n_channels()

                        def rgb(x, y):
                            offset = y * stride + x * channels
                            return tuple(pixels[offset:offset + 3])

                        w, h = g["width"], g["height"]
                        center = rgb(w // 2, h // 2)
                        assert center[0] > 160 and center[1] < 80, center
                        for x, y in ((1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2)):
                            color = rgb(x, y)
                            assert color[1] > 200 and color[0] < 40 and color[2] < 40, (x, y, color)
                    finally:
                        evaluate("global.__dockTestActors.forEach(a => a.destroy()); delete global.__dockTestActors")

                result = wait_for(lambda: status(revision), "dock status")
                assert result["errors"] == {}, result
                result = wait_for(
                    lambda: (lambda g: g if g["width"] == round(g["monitor"]["width"] * .6) else None)(geometry()),
                    "dock geometry",
                )
                monitor = result["monitor"]
                thickness = result["height"]
                assert result["x"] == monitor["x"] + (monitor["width"] - result["width"]) // 2, result
                assert result["y"] == monitor["y"] + monitor["height"] - result["height"] - 15, result
                wait_for(lambda: geometry()["work"]["height"] == monitor["height"] - result["height"] - 15,
                         "reserved work area")

                saved_config = manager.config_file.read_bytes()
                saved_heights = evaluate("global.settings.get_strv('panels-height')")
                original_style = evaluate(
                    "imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.get_style()")
                backup_calls = []
                manager.backup = lambda: backup_calls.append(True)
                theme_reloads = evaluate("""(() => {
                    let main = imports.ui.main;
                    global.__savedLoadTheme = main.loadTheme;
                    global.__previewThemeReloads = 0;
                    main.loadTheme = function(...args) {
                        global.__previewThemeReloads++;
                        return global.__savedLoadTheme.apply(this, args);
                    };
                    return global.__previewThemeReloads;
                })()""")
                evaluate("""(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    global.__previewFrames = [];
                    global.__previewPaint = global.stage.connect('after-paint', () =>
                        global.__previewFrames.push([p.actor.width, p.actor.height]));
                })()""")
                preview_times = []
                for step in range(20):
                    start = time.monotonic()
                    manager.preview({"color": "#336699", "opacity": 50 + step, "panels": {
                        "1": {"length": 50 + step, "gap": 10, "reserve": False,
                              "radius": step, "thickness": 40 + step},
                    }})
                    preview_times.append((time.monotonic() - start) * 1000)
                    time.sleep(.016)
                live = wait_for(lambda: (lambda g: g if g["height"] == 59 else None)(geometry()),
                                "direct thickness preview")
                preview_frames = evaluate("""(() => {
                    global.stage.disconnect(global.__previewPaint);
                    return global.__previewFrames;
                })()""")
                assert preview_frames and all(
                    round(monitor["width"] * .5) <= w <= round(monitor["width"] * .69)
                    for w, _h in preview_frames
                ), f"Painted panel width jumped outside the preview range: {preview_frames}"
                assert live["width"] == round(monitor["width"] * .69), live
                assert live["y"] == monitor["height"] - 59 - 10, live
                assert live["work"]["height"] == monitor["height"] - thickness - 15, live
                assert manager.config_file.read_bytes() == saved_config, "preview wrote the saved configuration"
                assert evaluate("global.settings.get_strv('panels-height')") == saved_heights
                assert not backup_calls, "preview created backups for intermediate values"
                assert evaluate("global.__previewThemeReloads") == theme_reloads, "preview reloaded the shell theme"
                preview_color = evaluate("""(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    let c = p.actor.get_theme_node().get_background_color();
                    return [c.red, c.green, c.blue, c.alpha];
                })()""")
                assert preview_color[:3] == [51, 102, 153] and abs(preview_color[3] - 176) <= 1, preview_color
                evaluate("""(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    global.__previewFrameWidths = [];
                    global.__previewPaint = global.stage.connect('after-paint', () =>
                        global.__previewFrameWidths.push(p.actor.width));
                })()""")
                manager.preview({"panels": {"1": {"length": 40, "gap": 20, "reserve": False, "thickness": 25}}})
                wait_for(lambda: geometry()["width"] == round(monitor["width"] * .4) and
                         geometry()["height"] == 25, "animated preview endpoint")
                frame_widths = evaluate("""(() => {
                    global.stage.disconnect(global.__previewPaint);
                    return global.__previewFrameWidths;
                })()""")
                intermediate = {w for w in frame_widths if round(monitor["width"] * .4) < w <
                                round(monitor["width"] * .69)}
                assert len(intermediate) >= 2, f"Preview jumped instead of interpolating: {frame_widths}"
                manager.clear_preview()
                wait_for(lambda: geometry()["height"] == thickness and
                         geometry()["width"] == round(monitor["width"] * .6), "preview restoration")
                assert evaluate(
                    "imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.get_style()"
                ) == original_style
                assert evaluate("global.__previewThemeReloads") == 0
                owner_connection = manager.preview_connection
                temporary_connection = Gio.DBusConnection.new_for_address_sync(
                    os.environ["DBUS_SESSION_BUS_ADDRESS"],
                    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                    None, None,
                )
                manager.preview_connection = temporary_connection
                manager.preview({"panels": {"1": {"radius": 17, "thickness": 55}}})
                wait_for(lambda: geometry()["height"] == 55, "temporary client preview")
                temporary_connection.close_sync(None)
                manager.preview_connection = owner_connection
                wait_for(lambda: geometry()["height"] == thickness, "preview cleanup after client disconnect")
                assert manager.config_file.read_bytes() == saved_config
                evaluate("imports.ui.main.loadTheme = global.__savedLoadTheme; delete global.__savedLoadTheme")
                print(f"Direct preview: {len(preview_times)} updates, "
                      f"median {sorted(preview_times)[len(preview_times) // 2]:.1f} ms; "
                      f"{len(preview_frames)} rendered frames without geometry resets; "
                      "no theme reload, GSettings write or intermediate backup", flush=True)

                check_menu(1)
                check_menu(1, applet=True)
                check_drop_target("""imports.ui.main.panelManager.getPanels()
                    .find(p => p && p.panelId === 1)._leftBox.get_children().find(a => a._applet)""")

                radius_code = """(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    return p.actor.get_theme_node().get_border_radius(imports.gi.St.Corner.TOPLEFT);
                })()"""
                style_code = "imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.get_style()"
                evaluate("imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.set_style('font-weight: normal; background-color: rgb(255, 0, 0);')")
                original_radius = evaluate(radius_code)
                revision = manager.apply_radius("1", 16)
                result = wait_for(lambda: status(revision), "rounded corner status")
                assert result["errors"] == {}, result
                wait_for(lambda: evaluate(radius_code) == 16, "computed panel radius")
                assert geometry()["width"] == round(monitor["width"] * .6), "radius changed dock length"
                check_rendered_corners(1)
                assert evaluate("""imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1)
                    ._rightBox.get_children().some(a => a.get_style_class_name()
                        && a.get_style_class_name().includes('cornerbar-cinnamon-org-applet'))"""), \
                    "cornerbar applet was not loaded"
                check_rendered_corners(1, inject_edges=False)
                revision = manager.apply_radius("1", 50)
                result = wait_for(lambda: status(revision), "maximum rounded corner status")
                assert result["errors"] == {}, result
                check_rendered_corners(1)

                revision = manager.apply("1", 50, 20, False)
                result = wait_for(lambda: status(revision), "updated dock status")
                assert result["errors"] == {}, result
                wait_for(lambda: geometry()["width"] == round(monitor["width"] * .5), "updated dock geometry")
                wait_for(lambda: geometry()["work"]["height"] == monitor["height"], "overlap work area")
                check_menu(1, applet=True)

                revision = manager.reset("1")
                wait_for(lambda: status(revision), "dock reset")
                wait_for(lambda: evaluate(radius_code) == original_radius, "restored panel radius")
                assert evaluate(style_code) == "font-weight: normal; background-color: rgb(255, 0, 0);", "original inline style was lost"
                wait_for(lambda: geometry()["width"] == monitor["width"], "restored panel geometry")
                wait_for(lambda: geometry()["work"]["height"] == monitor["height"] - thickness,
                         "restored panel work area")
                assert evaluate("""(() => {
                    let m = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1)._context_menu;
                    return JSON.stringify(m._calculatePosition()) ===
                        JSON.stringify(global.__originalMenuPosition.call(m));
                })()"""), "reset panel menu did not retain Cinnamon positioning"

                padded_style = "background-color: rgb(255, 0, 0); padding-left: 32px; padding-right: 35px;"
                evaluate(f"imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.set_style({json.dumps(padded_style)})")
                revision = manager.apply_radius("1", 16)
                wait_for(lambda: status(revision), "rounded panel with existing padding")
                assert evaluate("""(() => {
                    let node = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1)
                        .actor.get_theme_node();
                    return [node.get_padding(imports.gi.St.Side.LEFT), node.get_padding(imports.gi.St.Side.RIGHT)];
                })()""") == [32, 35], "existing padding was reduced"
                revision = manager.apply_radius("1", 0)
                wait_for(lambda: status(revision), "zero-radius padding status")
                assert evaluate(style_code) == padded_style + " border-radius: 0px;"
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "padded panel reset")
                assert evaluate(style_code) == padded_style, "original padding was not restored"
                evaluate("imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.set_style('font-weight: normal; background-color: rgb(255, 0, 0);')")

                zone_code = """(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    let St = imports.gi.St;
                    return Object.fromEntries([["left", p._leftBox], ["center", p._centerBox], ["right", p._rightBox]]
                        .map(([name, box]) => {
                            let node = box.get_theme_node();
                            return [name, {left: node.get_padding(St.Side.LEFT), right: node.get_padding(St.Side.RIGHT),
                                           spacing: node.lookup_length("spacing", false)[1] || 0,
                                           style: box.get_style()}];
                        }));
                })()"""
                before_zones = evaluate(zone_code)
                gap_code = """(() => {
                    let c = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1)
                        ._leftBox.get_children().filter(a => a.visible);
                    return c.length > 1 ? c[1].x - (c[0].x + c[0].width) : null;
                })()"""
                group_code = """(() => {
                    let p = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1);
                    let left = p._leftBox.get_children().filter(a => a.visible);
                    let right = p._rightBox.get_children().filter(a => a.visible && a.width > 0);
                    let apps = left.findIndex(a => a.get_style_class_name().includes('grouped-window-list'));
                    return {menu: Math.round(left[0].x), apps: Math.round(left[apps].x - left[apps - 1].x - left[apps - 1].width),
                            system: Math.round(right[0].x)};
                })()"""
                def settled(code):
                    previous = None
                    for _ in range(40):
                        current = evaluate(code)
                        if current == previous:
                            return current
                        previous = current
                        time.sleep(.3)
                    raise AssertionError(f"layout did not settle: {previous}")

                before_groups = settled(group_code)
                before_gap = settled(gap_code)
                assert before_gap is not None, "left zone needs two applets"
                revision = manager.apply_zones("1", {"left": {"inset": 30, "spacing": 12}, "center": {"inset": 20}})
                result = wait_for(lambda: status(revision), "zone spacing status")
                assert result["errors"] == {}, result
                zones = evaluate(zone_code)
                assert zones["left"]["left"] == 30 and zones["left"]["spacing"] == 12, zones
                assert zones["center"]["left"] == 20 and zones["center"]["right"] == 20, zones
                assert zones["right"] == before_zones["right"], "untouched zone changed"
                assert zones["left"]["right"] == before_zones["left"]["right"], "zone changed on the wrong side"
                wait_for(lambda: evaluate(gap_code) == 12, "applet spacing was not rendered")
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "zone spacing reset")
                assert evaluate(zone_code) == before_zones, "zone styles were not restored"
                assert settled(group_code) == before_groups
                revision = manager.apply_groups("1", {"menu": 10, "apps": 25, "system": 15})
                result = wait_for(lambda: status(revision), "group spacing status")
                assert result["errors"] == {}, result
                wait_for(lambda: evaluate(group_code) == {
                    "menu": before_groups["menu"] + 10, "apps": before_groups["apps"] + 25,
                    "system": before_groups["system"] + 15}, "group spacing was not rendered")
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "group spacing reset")
                wait_for(lambda: evaluate(group_code) == before_groups, "group margins were not restored")

                evaluate("global.settings.set_strv('panels-enabled', ['1:0:bottom','2:0:left'])")
                wait_for(lambda: evaluate("imports.ui.main.panelManager.getPanels().some(p => p && p.panelId === 2)"),
                         "vertical panel")
                revision = manager.apply("2", 50, 10, True)
                result = wait_for(lambda: status(revision), "vertical dock status")
                assert result["errors"] == {}, result
                vertical = wait_for(
                    lambda: (lambda g: g if g["height"] == round(g["monitor"]["height"] * .5) else None)(geometry(2)),
                    "vertical dock geometry",
                )
                assert vertical["x"] == monitor["x"] + 10, vertical
                assert vertical["y"] == monitor["y"] + (monitor["height"] - vertical["height"]) // 2, vertical
                assert geometry()["width"] == monitor["width"], "other panel was changed"
                wait_for(lambda: geometry(2)["work"]["x"] == monitor["x"] + 10 + vertical["width"],
                         "reserved vertical work area")
                check_menu(2)
                evaluate("""(() => {
                    global.__testApplets = global.settings.get_strv('enabled-applets');
                    global.__testEditMode = global.settings.get_boolean('panel-edit-mode');
                    global.settings.set_boolean('panel-edit-mode', true);
                    global.__testLauncherId = global.settings.get_int('next-applet-id');
                    global.settings.set_int('next-applet-id', global.__testLauncherId + 1);
                    global.settings.set_strv('enabled-applets', global.__testApplets.concat(
                        ['panel2:left:0:panel-launchers@cinnamon.org:' + global.__testLauncherId]));
                })()""")
                try:
                    launcher = """imports.ui.main.AppletManager.get_object_for_uuid(
                        'panel-launchers@cinnamon.org', String(global.__testLauncherId))"""
                    wait_for(lambda: evaluate(f"!!({launcher})"), "left panel launcher applet")
                    check_drop_target(f"({launcher}).launchersBox.actor")
                    result = evaluate("""(() => {
                        let launcher = %s;
                        let source = {isDraggableApp: true, get_app_id: () => 'cinnamon-settings.desktop'};
                        let box = launcher.launchersBox;
                        let motion = box.handleDragOver(source, null, 2, 2, 0);
                        let accepted = box.acceptDrop(source, null, 2, 2, 0);
                        return {motion, accepted, launchers: launcher.launcherList,
                                panel: launcher.panel.panelId};
                    })()""" % launcher)
                    assert result["accepted"] and result["panel"] == 2, result
                    assert "cinnamon-settings.desktop" in result["launchers"], result
                finally:
                    evaluate("""(() => {
                        global.settings.set_strv('enabled-applets', global.__testApplets);
                        global.settings.set_boolean('panel-edit-mode', global.__testEditMode);
                        delete global.__testApplets;
                        delete global.__testEditMode;
                        delete global.__testLauncherId;
                    })()""")
                evaluate("imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 2).actor.set_style('background-color: rgb(255, 0, 0);')")
                revision = manager.apply_radius("2", 16)
                result = wait_for(lambda: status(revision), "vertical rounded corner status")
                assert result["errors"] == {}, result
                check_rendered_corners(2)
                revision = manager.apply("2", 50, 10, False)
                wait_for(lambda: status(revision), "vertical overlap status")
                wait_for(lambda: geometry(2)["work"]["x"] == monitor["x"], "vertical overlap work area")
                revision = manager.reset("2")
                wait_for(lambda: status(revision), "vertical dock reset")
                wait_for(lambda: geometry(2)["x"] == monitor["x"], "restored vertical panel")

                before = geometry(2)
                revision = manager.apply_radius("2", 18)
                result = wait_for(lambda: status(revision), "radius-only status")
                assert result["errors"] == {}, result
                wait_for(lambda: evaluate("""imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 2)
                    .actor.get_theme_node().get_border_radius(imports.gi.St.Corner.TOPLEFT)""") == 18,
                         "radius-only computed radius")
                assert geometry(2)["height"] == before["height"] and geometry(2)["x"] == before["x"], \
                    "radius-only adjustment changed panel geometry"
                for radius in (0, 50):
                    revision = manager.apply_radius("2", radius)
                    wait_for(lambda: status(revision), "radius boundary status")
                    wait_for(lambda: evaluate("""(() => {
                        let node = imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 2)
                            .actor.get_theme_node();
                        let c = imports.gi.St.Corner;
                        return [c.TOPLEFT, c.TOPRIGHT, c.BOTTOMLEFT, c.BOTTOMRIGHT]
                            .every(corner => node.get_border_radius(corner) === %d);
                    })()""" % radius), "all corner radii")
                    assert evaluate(style_code) == "font-weight: normal; background-color: rgb(255, 0, 0);", "other panel style was changed"
                revision = manager.reset("2")
                wait_for(lambda: status(revision), "radius-only reset")

                revision = manager.apply("1", 60, 15, False)
                wait_for(lambda: status(revision), "dock before autohide")
                evaluate("global.settings.set_strv('panels-autohide', ['1:true','2:false'])")
                wait_for(lambda: status(revision) and "1" in status(revision)["errors"],
                         "autohide incompatibility")
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "reset after autohide change")
                revision = manager.apply_radius("1", 13)
                result = wait_for(lambda: status(revision), "radius with autohide")
                assert result["errors"] == {}, result
                wait_for(lambda: evaluate(radius_code) == 13, "computed radius with autohide")
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "reset radius with autohide")
                evaluate("global.settings.set_strv('panels-autohide', ['1:false','2:false'])")
                evaluate("global.settings.set_strv('panels-enabled', ['1:0:top','2:0:right'])")
                wait_for(lambda: evaluate(
                    "imports.ui.main.panelManager.getPanels().some(p => p && p.panelId === 2 && p.panelPosition === 3)"
                ), "panel repositioning")
                revision = manager.apply("1", 60, 12, False)
                wait_for(lambda: status(revision), "top dock status")
                wait_for(lambda: geometry()["y"] == monitor["y"] + 12, "top dock gap")
                check_menu(1)
                check_menu(1, applet=True)
                evaluate("imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 1).actor.set_style('background-color: rgb(255, 0, 0);')")
                revision = manager.apply_radius("1", 16)
                wait_for(lambda: status(revision), "top rounded corner status")
                check_rendered_corners(1)
                revision = manager.apply("2", 50, 11, False)
                wait_for(lambda: status(revision), "right dock status")
                wait_for(lambda: (lambda g: g["x"] == monitor["x"] + monitor["width"] - g["width"] - 11)(geometry(2)),
                         "right dock gap")
                check_menu(2)
                evaluate("imports.ui.main.panelManager.getPanels().find(p => p && p.panelId === 2).actor.set_style('background-color: rgb(255, 0, 0);')")
                revision = manager.apply_radius("2", 16)
                wait_for(lambda: status(revision), "right rounded corner status")
                check_rendered_corners(2)
                revision = manager.reset("1")
                wait_for(lambda: status(revision), "top dock reset")
                revision = manager.reset("2")
                wait_for(lambda: status(revision), "right dock reset")

                evaluate("global.settings.set_strv('enabled-extensions', [])")
                wait_for(lambda: UUID not in call(
                    "GetRunningXletUUIDs", GLib.Variant("(s)", ("extension",)), "(as)"
                )[0], "extension unload")
                assert evaluate("imports.ui.popupMenu.PopupMenu.prototype._calculatePosition === global.__originalMenuPosition"), \
                    "Cinnamon menu positioning was not restored"
                legacy = b"function init() {}\nfunction enable() {}\nfunction disable() {}\n"
                (manager.extension_dir / "extension.js").write_bytes(legacy)
                evaluate(f"global.settings.set_strv('enabled-extensions', ['{UUID}'])")
                wait_for(lambda: UUID in call(
                    "GetRunningXletUUIDs", GLib.Variant("(s)", ("extension",)), "(as)"
                )[0], "previous extension load")
                with patch("cinnamon_customizer.dock.PREVIOUS_EXTENSION_HASH", hashlib.sha256(legacy).hexdigest()):
                    revision = manager.apply_radius("1", 19)
                result = wait_for(lambda: status(revision), "extension upgrade and reload")
                assert result["errors"] == {}, result
                wait_for(lambda: evaluate(radius_code) == 19, "upgraded extension radius")
                evaluate("""(() => {
                    let prototype = imports.ui.popupMenu.PopupMenu.prototype;
                    let previous = prototype._calculatePosition;
                    global.__otherMenuPosition = function() { return previous.call(this); };
                    prototype._calculatePosition = global.__otherMenuPosition;
                    global.settings.set_strv('enabled-extensions', []);
                })()""")
                wait_for(lambda: UUID not in call(
                    "GetRunningXletUUIDs", GLib.Variant("(s)", ("extension",)), "(as)"
                )[0], "extension unload with another menu override")
                assert evaluate("imports.ui.popupMenu.PopupMenu.prototype._calculatePosition === global.__otherMenuPosition"), \
                    "another extension's menu override was overwritten"
                print("Xephyr dock, menus, launcher drop, radius, upgrade and reset: OK")
            except Exception:
                log.flush()
                print(log_path.read_text(errors="replace")[-8000:])
                raise
            finally:
                for process in (cinnamon, xephyr):
                    if process and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()


if __name__ == "__main__":
    main()
