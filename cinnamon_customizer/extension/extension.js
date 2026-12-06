const {Cinnamon, Clutter, Gio, GLib, St} = imports.gi;
const ByteArray = imports.byteArray;
const Main = imports.ui.main;
const PopupMenu = imports.ui.popupMenu;

const STATE_DIR = GLib.build_filenamev([GLib.get_user_state_dir(), "cinnamon-customizer"]);
const CONFIG_PATH = GLib.build_filenamev([STATE_DIR, "dock-layout.json"]);
const STATUS_PATH = GLib.build_filenamev([STATE_DIR, "dock-status.json"]);
const ZONE_KEYS = {inset: [0, 200], spacing: [0, 40]};
const GROUP_KEYS = ["menu", "apps", "system", "buttons"];
const APP_CLASSES = ["grouped-window-list", "window-list", "panel-launchers"];

function validGroups(groups) {
    return groups && typeof groups === "object" && !Array.isArray(groups) && Object.keys(groups).length > 0 &&
        Object.entries(groups).every(([key, value]) => GROUP_KEYS.includes(key) && Number.isInteger(value) &&
            value >= 0 && value <= 200);
}

function appletGroup(actor) {
    let classes = (actor.get_style_class_name() || "").split(" ");
    if (classes.includes("applet-separator"))
        return null;
    if (classes.includes("menu-cinnamon-org-applet") || classes.includes("classic-menu-fredcw-applet"))
        return "menu";
    if (APP_CLASSES.some(name => classes.includes(`${name}-cinnamon-org-applet`)))
        return "apps";
    return "system";
}

function validZones(zones) {
    return zones && typeof zones === "object" && !Array.isArray(zones) && Object.keys(zones).length > 0 &&
        Object.entries(zones).every(([zone, values]) => ["left", "center", "right"].includes(zone) &&
            values && typeof values === "object" && !Array.isArray(values) && Object.keys(values).length > 0 &&
            Object.entries(values).every(([key, value]) => key in ZONE_KEYS && Number.isInteger(value) &&
                value >= ZONE_KEYS[key][0] && value <= ZONE_KEYS[key][1]));
}

const PREVIEW_IFACE = `<node><interface name="io.github.CinnamonCustomizer">
    <method name="Preview"><arg type="s" direction="in"/><arg type="s" direction="out"/></method>
    <method name="ClearPreview"/>
</interface></node>`;

let controller = null;

class DockController {
    constructor() {
        this.records = new Map();
        this.blocked = new Map();
        this.idle = 0;
        this.lastStatus = "";
        this.preview = {panels: {}};
        this.previewOwner = null;
        this.previewWatch = 0;
        this.savedConfig = {revision: "", panels: {}};
        this.configDirty = true;
        this.dbus = Gio.DBusExportedObject.wrapJSObject(PREVIEW_IFACE, this);
        this.dbus.export(Gio.DBus.session, "/org/Cinnamon/Customizer");
        this.monitor = Gio.File.new_for_path(STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, null);
        this.monitorId = this.monitor.connect("changed", (_monitor, file, other) => {
            if ((file && file.get_basename() === "dock-layout.json") ||
                (other && other.get_basename() === "dock-layout.json")) {
                this.configDirty = true;
                this.schedule();
            }
        });
        this.settingsIds = [
            global.settings.connect("changed::panels-enabled", () => this.schedule()),
            global.settings.connect("changed::panels-height", () => this.schedule()),
            global.settings.connect("changed::panels-autohide", () => this.schedule())
        ];
        this.monitorsId = Main.layoutManager.connect("monitors-changed", () => this.schedule());
        this.originalMenuPosition = PopupMenu.PopupMenu.prototype._calculatePosition;
        let controller = this;
        this.menuPosition = function() {
            let [x, y] = controller.originalMenuPosition.call(this);
            let actor = this.getPanel();
            let panel = actor && actor._delegate;
            let record = panel && controller.records.get(String(panel.panelId));
            if (!record || !record.geometry || record.panel !== panel)
                return [x, y];
            let [px, py] = actor.get_transformed_position();
            let [width, height] = actor.get_transformed_size();
            let [, , menuWidth, menuHeight] = this.actor.get_preferred_size();
            if (this._orientation === St.Side.TOP || this._orientation === St.Side.BOTTOM) {
                y = this.sideFlipped ? Math.min(y, py - menuHeight) : Math.max(y, py + height);
            } else {
                x = this.sideFlipped ? Math.min(x, px - menuWidth) : Math.max(x, px + width);
            }
            return [Math.round(x), Math.round(y)];
        };
        PopupMenu.PopupMenu.prototype._calculatePosition = this.menuPosition;
        this.schedule();
    }

    schedule() {
        if (!this.idle) {
            this.idle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this.idle = 0;
                this.update();
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    load() {
        if (!GLib.file_test(CONFIG_PATH, GLib.FileTest.EXISTS))
            return {revision: "", panels: {}};
        let [ok, bytes] = GLib.file_get_contents(CONFIG_PATH);
        if (!ok)
            throw new Error("Dock-Konfiguration konnte nicht gelesen werden");
        let config = JSON.parse(ByteArray.toString(bytes));
        if (!config || typeof config.revision !== "string" ||
            !config.panels || Array.isArray(config.panels) || typeof config.panels !== "object")
            throw new Error("Ungültige Dock-Konfiguration");
        return config;
    }

    PreviewAsync([text], invocation) {
        try {
            let owner = invocation.get_sender();
            if (this.previewOwner && this.previewOwner !== owner)
                throw new Error("Eine andere Anwendung verwendet die Panel-Vorschau");
            let values = JSON.parse(text);
            if (!values || typeof values !== "object" || !values.panels || Array.isArray(values.panels) ||
                typeof values.panels !== "object" || Object.keys(values).some(k => !["panels", "color", "opacity"].includes(k)))
                throw new Error("Ungültige Panel-Vorschau");
            if (("color" in values || "opacity" in values) &&
                (!/^#[0-9a-fA-F]{6}$/.test(values.color) || !Number.isInteger(values.opacity) ||
                 values.opacity < 0 || values.opacity > 100))
                throw new Error("Ungültige Vorschaufarbe");
            for (let [id, options] of Object.entries(values.panels)) {
                if (!/^[0-9]+$/.test(id) || !options || typeof options !== "object" ||
                    Array.isArray(options) || Object.keys(options).some(k =>
                        !["length", "gap", "reserve", "radius", "thickness", "zones", "groups"].includes(k)) ||
                    ("groups" in options && !validGroups(options.groups)) ||
                    ("zones" in options && !validZones(options.zones)) ||
                    ("thickness" in options && (!Number.isInteger(options.thickness) ||
                        options.thickness < 20 || options.thickness > 60)))
                    throw new Error("Ungültige Panel-Vorschau");
            }
            if (!this.previewOwner) {
                this.previewOwner = owner;
                this.previewWatch = Gio.bus_watch_name_on_connection(
                    Gio.DBus.session, owner, Gio.BusNameWatcherFlags.NONE, null, () => this.clearPreview());
            }
            this.preview = values;
            let errors = this.update();
            invocation.return_value(new GLib.Variant("(s)", [JSON.stringify(errors)]));
        } catch (error) {
            invocation.return_dbus_error("io.github.CinnamonCustomizer.Error", String(error));
        }
    }

    ClearPreviewAsync(_params, invocation) {
        if (this.previewOwner && this.previewOwner !== invocation.get_sender()) {
            invocation.return_dbus_error("io.github.CinnamonCustomizer.Error", "Die Vorschau gehört einer anderen Anwendung");
            return;
        }
        this.clearPreview();
        invocation.return_value(null);
    }

    clearPreview() {
        if (this.previewWatch)
            Gio.bus_unwatch_name(this.previewWatch);
        this.previewWatch = 0;
        this.previewOwner = null;
        this.preview = {panels: {}};
        this.configDirty = true;
        this.update();
    }

    add(panel) {
        let record = {panel, allocationId: 0, destroyId: 0, styleId: 0, strut: null,
                      originalStyle: panel.actor.get_style(), appliedStyle: null, padding: null,
                      geometry: false, geometryTarget: null, zoneStyles: null, groupStyles: new Map(),
                      buttons: {orig: null, handlers: []}, childSignals: []};
        for (let box of [panel._leftBox, panel._centerBox, panel._rightBox]) {
            record.childSignals.push([box, box.connect("actor-added", () => this.schedule())]);
            record.childSignals.push([box, box.connect("actor-removed", () => this.schedule())]);
        }
        record.allocationId = panel.actor.connect("notify::allocation", () => this.schedule());
        record.styleId = panel.actor.connect("notify::style", () => this.schedule());
        record.destroyId = panel.actor.connect("destroy", () => {
            this.remove(String(panel.panelId), true);
            this.schedule();
        });
        this.records.set(String(panel.panelId), record);
        return record;
    }

    remove(id, destroyed = false) {
        let record = this.records.get(id);
        if (!record)
            return;
        this.records.delete(id);
        if (record.strut) {
            Main.layoutManager.removeChrome(record.strut);
            record.strut.destroy();
        }
        if (!destroyed) {
            for (let [box, signal] of record.childSignals)
                box.disconnect(signal);
            record.panel.actor.disconnect(record.allocationId);
            record.panel.actor.disconnect(record.destroyId);
            record.panel.actor.disconnect(record.styleId);
            this.stopGeometryAnimation(record);
            this.applyZones(record, {});
            this.applyGroups(record, {});
            this.applyButtons(record, {});
            if (record.appliedStyle !== null && record.panel.actor.get_style() === record.appliedStyle)
                record.panel.actor.set_style(record.originalStyle);
            if (record.geometry) {
                Main.layoutManager._chrome.modifyActorParams(record.panel.actor,
                    {affectsStruts: !record.panel.isHideable()});
                record.panel._monitorsChanged = true;
                record.panel._moveResizePanel();
            }
        }
        Main.layoutManager.updateChrome();
    }

    applyZones(record, config) {
        let panel = record.panel;
        let boxes = {left: panel._leftBox, center: panel._centerBox, right: panel._rightBox};
        let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
        let edges = horizontal ? ["left", "right"] : ["top", "bottom"];
        if (!config.zones && !record.zoneStyles)
            return;
        record.zoneStyles = record.zoneStyles || {};
        for (let [zone, box] of Object.entries(boxes)) {
            let values = config.zones && config.zones[zone];
            let saved = record.zoneStyles[zone];
            if (!values) {
                if (saved && box.get_style() === saved.applied)
                    box.set_style(saved.original);
                delete record.zoneStyles[zone];
                continue;
            }
            if (!saved || box.get_style() !== saved.applied)
                saved = record.zoneStyles[zone] = {original: box.get_style(), applied: null};
            let style = saved.original || "";
            if (style.trim() && !style.trim().endsWith(";"))
                style += ";";
            if ("inset" in values) {
                let sides = zone === "left" ? [edges[0]] : zone === "right" ? [edges[1]] : edges;
                for (let side of sides)
                    style += ` padding-${side}: ${values.inset}px;`;
            }
            if ("spacing" in values)
                style += ` spacing: ${values.spacing}px;`;
            if (box.get_style() !== style)
                box.set_style(style);
            saved.applied = style;
        }
        if (!config.zones)
            record.zoneStyles = null;
    }

    applyGroups(record, config) {
        let panel = record.panel;
        let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
        let before = horizontal ? "left" : "top";
        let actors = [panel._leftBox, panel._centerBox, panel._rightBox].flatMap(box => box.get_children());
        let targets = new Map();
        if (config.groups) {
            for (let group of GROUP_KEYS.filter(key => key !== "buttons")) {
                if (!(group in config.groups))
                    continue;
                let members = actors.filter(actor => appletGroup(actor) === group);
                let first = members.find(actor => actor.visible && actor.width > 0) || members[0];
                if (first)
                    targets.set(first, ` margin-${before}: ${config.groups[group]}px;`);
            }
        }
        for (let [actor, saved] of Array.from(record.groupStyles)) {
            if (!actors.includes(actor)) {
                record.groupStyles.delete(actor);
            } else if (!targets.has(actor)) {
                if (actor.get_style() === saved.applied)
                    actor.set_style(saved.original);
                record.groupStyles.delete(actor);
            }
        }
        for (let [actor, margin] of targets) {
            let saved = record.groupStyles.get(actor);
            if (!saved || actor.get_style() !== saved.applied)
                saved = {original: actor.get_style(), applied: null};
            let style = saved.original || "";
            if (style.trim() && !style.trim().endsWith(";"))
                style += ";";
            style += margin;
            if (actor.get_style() !== style)
                actor.set_style(style);
            saved.applied = style;
            record.groupStyles.set(actor, saved);
        }
    }

    applyButtons(record, config) {
        let panel = record.panel;
        let state = record.buttons;
        let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
        let pattern = horizontal ? /margin-right:\s*-?\d+px;?/g : /margin-bottom:\s*-?\d+px;?/g;
        let side = horizontal ? "right" : "bottom";
        let gap = config.groups && "buttons" in config.groups ? config.groups.buttons : null;
        let isItem = actor => (actor.get_style_class_name() || "").includes("grouped-window-list-item-box");
        let setMargin = (item, value) => {
            let style = item.get_style() || "";
            if (state.orig === null) {
                let match = style.match(pattern);
                state.orig = match ? parseInt(match[0].replace(/\D/g, ""), 10) : 6;
            }
            let next = style.replace(pattern, "").trim();
            if (next && !next.endsWith(";"))
                next += ";";
            next += ` margin-${side}: ${value}px;`;
            if (style !== next)
                item.set_style(next);
        };
        for (let [actor, id] of state.handlers) {
            try {
                actor.disconnect(id);
            } catch (error) {
                // Der Aktor wurde bereits zerstört.
            }
        }
        state.handlers = [];
        let containers = [panel._leftBox, panel._centerBox, panel._rightBox]
            .flatMap(box => box.get_children())
            .filter(actor => (actor.get_style_class_name() || "").includes("grouped-window-list-cinnamon-org-applet"))
            .flatMap(actor => actor.get_children());
        for (let container of containers) {
            if (gap === null) {
                if (state.orig !== null)
                    container.get_children().filter(isItem).forEach(item => setMargin(item, state.orig));
                continue;
            }
            let hook = item => {
                state.handlers.push([item, item.connect("notify::style", () => {
                    if (isItem(item))
                        setMargin(item, gap);
                })]);
                if (isItem(item))
                    setMargin(item, gap);
            };
            state.handlers.push([container, container.connect("actor-added", (_actor, child) => hook(child))]);
            container.get_children().forEach(hook);
        }
    }

    apply(record, config) {
        let panel = record.panel;
        this.applyZones(record, config);
        this.applyGroups(record, config);
        this.applyButtons(record, config);
        let live = this.preview.panels[String(panel.panelId)];
        if ("radius" in config || "color" in config) {
            let current = panel.actor.get_style();
            if (record.appliedStyle === null) {
                record.originalStyle = current;
                let node = panel.actor.get_theme_node();
                record.padding = [St.Side.TOP, St.Side.RIGHT, St.Side.BOTTOM, St.Side.LEFT]
                    .map(side => node.get_padding(side) / global.ui_scale);
            }
            if (record.appliedStyle !== null && current !== record.appliedStyle && current !== record.originalStyle)
                throw new Error("Der Panel-Stil wurde extern geändert");
            let original = record.originalStyle || "";
            let separator = original.trim() && !original.trim().endsWith(";") ? ";" : "";
            let style = original + separator;
            if ("color" in config) {
                let rgb = [1, 3, 5].map(i => parseInt(config.color.slice(i, i + 2), 16));
                style += ` background-color: rgba(${rgb.join(",")},${config.opacity / 100});` +
                    " background-image: none; background-gradient-direction: none;";
            }
            if ("radius" in config)
                style += ` border-radius: ${config.radius}px;`;
            if (live || "color" in this.preview)
                style += " transition-duration: 80ms;";
            if (config.radius > 0) {
                let inset = Math.min(config.radius, (config.thickness || panel._getScaledPanelHeight() / global.ui_scale) / 2);
                let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
                let sides = horizontal ? [[1, "right"], [3, "left"]] : [[0, "top"], [2, "bottom"]];
                for (let [index, side] of sides)
                    style += ` padding-${side}: ${Math.max(record.padding[index], inset)}px;`;
            }
            if (current !== style) {
                let previousGeometry = live && record.geometry
                    ? [panel.actor.x, panel.actor.y, panel.actor.width, panel.actor.height] : null;
                panel.actor.set_style(style);
                // Cinnamon's style-changed handler resets geometry and cancels transitions.
                panel.actor.ensure_style();
                if (previousGeometry) {
                    this.stopGeometryAnimation(record);
                    panel.actor.set_position(previousGeometry[0], previousGeometry[1]);
                    panel.actor.set_size(previousGeometry[2], previousGeometry[3]);
                }
            }
            record.appliedStyle = style;
        } else if (record.appliedStyle !== null) {
            if (panel.actor.get_style() === record.appliedStyle)
                panel.actor.set_style(record.originalStyle);
            record.appliedStyle = null;
            record.padding = null;
        }
        if (!("length" in config) && !("thickness" in config)) {
            if (record.geometry) {
                this.stopGeometryAnimation(record);
                if (record.strut) {
                    Main.layoutManager.removeChrome(record.strut);
                    record.strut.destroy();
                    record.strut = null;
                }
                Main.layoutManager._chrome.modifyActorParams(panel.actor,
                    {affectsStruts: !panel.isHideable()});
                panel._monitorsChanged = true;
                panel._moveResizePanel();
                record.geometry = false;
            }
            return;
        }
        let monitor = global.display.get_monitor_geometry(panel.monitorIndex);
        let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
        let thickness = "thickness" in config ? config.thickness * global.ui_scale : panel._getScaledPanelHeight();
        let gap = (config.gap || 0) * global.ui_scale;
        let span = horizontal ? monitor.width : monitor.height;
        let depth = horizontal ? monitor.height : monitor.width;
        let length = Math.round(span * (config.length || 100) / 100);
        if (gap + thickness >= depth)
            throw new Error("Randabstand ist für diesen Monitor zu groß");
        let x, y, width, height, sx, sy, sw, sh;
        if (horizontal) {
            width = length;
            height = thickness;
            x = monitor.x + Math.floor((monitor.width - width) / 2);
            y = panel.panelPosition === 0 ? monitor.y + gap : monitor.y + monitor.height - gap - height;
            sx = monitor.x;
            sy = panel.panelPosition === 0 ? monitor.y : monitor.y + monitor.height - gap - height;
            sw = monitor.width;
            sh = gap + height;
        } else {
            width = thickness;
            height = length;
            x = panel.panelPosition === 2 ? monitor.x + gap : monitor.x + monitor.width - gap - width;
            y = monitor.y + Math.floor((monitor.height - height) / 2);
            sx = panel.panelPosition === 2 ? monitor.x : monitor.x + monitor.width - gap - width;
            sy = monitor.y;
            sw = gap + width;
            sh = monitor.height;
        }
        Main.layoutManager._chrome.modifyActorParams(panel.actor, {affectsStruts: false});
        record.geometry = true;
        let reserve = config.reserve !== false;
        if (live && ("length" in live || "thickness" in live)) {
            // Keep maximized windows still until the preview is saved.
            let saved = this.savedConfig.panels[String(panel.panelId)] || {};
            let depth = panel._getScaledPanelHeight() + (saved.gap || 0) * global.ui_scale;
            reserve = saved.reserve !== false;
            if (horizontal) {
                sy = panel.panelPosition === 0 ? monitor.y : monitor.y + monitor.height - depth;
                sh = depth;
            } else {
                sx = panel.panelPosition === 2 ? monitor.x : monitor.x + monitor.width - depth;
                sw = depth;
            }
        }
        if (reserve) {
            if (!record.strut) {
                record.strut = new Clutter.Actor({opacity: 0, reactive: false});
                Cinnamon.util_set_hidden_from_pick(record.strut, true);
                record.strut.set_position(sx, sy);
                record.strut.set_size(sw, sh);
                Main.layoutManager.addChrome(record.strut, {affectsInputRegion: false, affectsStruts: true});
            } else {
                record.strut.set_position(sx, sy);
                record.strut.set_size(sw, sh);
            }
        } else if (record.strut) {
            Main.layoutManager.removeChrome(record.strut);
            record.strut.destroy();
            record.strut = null;
        }
        let target = [x, y, width, height].join(":");
        let atTarget = panel.actor.x === x && panel.actor.y === y &&
            panel.actor.width === width && panel.actor.height === height;
        if (live) {
            let moving = ["x", "y", "width", "height"].some(key => panel.actor.get_transition(key));
            if (record.geometryTarget !== target || (!moving && !atTarget)) {
                record.geometryTarget = target;
                panel.actor.ease({x, y, width, height, duration: 80, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
            }
        } else {
            this.stopGeometryAnimation(record);
            if (!atTarget) {
                panel.actor.set_size(width, height);
                panel.actor.set_position(x, y);
            }
        }
        panel._setClipRegion(false);
        panel._clearPanelBarriers();
        Main.layoutManager.updateChrome();
    }

    stopGeometryAnimation(record) {
        if (record.geometryTarget === null)
            return;
        for (let key of ["x", "y", "width", "height"])
            record.panel.actor.remove_transition(key);
        record.geometryTarget = null;
    }

    update() {
        let config;
        try {
            if (this.configDirty) {
                this.savedConfig = this.load();
                this.configDirty = false;
            }
            config = {revision: this.savedConfig.revision, panels: {}};
            for (let [id, options] of Object.entries(this.savedConfig.panels))
                config.panels[id] = Object.assign({}, options);
            for (let [id, options] of Object.entries(this.preview.panels))
                config.panels[id] = Object.assign(config.panels[id] || {}, options);
            let panels = Main.panelManager.getPanels().filter(panel => panel);
            if ("color" in this.preview) {
                for (let panel of panels) {
                    let id = String(panel.panelId);
                    config.panels[id] = Object.assign(config.panels[id] || {},
                        {color: this.preview.color, opacity: this.preview.opacity});
                }
            }
            let active = new Map(panels.map(panel => [String(panel.panelId), panel]));
            for (let id of this.blocked.keys()) {
                if (!config.panels[id])
                    this.blocked.delete(id);
            }
            for (let [id, record] of this.records) {
                if (!config.panels[id] || active.get(id) !== record.panel)
                    this.remove(id);
            }
            let errors = {};
            for (let [id, options] of Object.entries(config.panels)) {
                try {
                    let blocked = this.blocked.get(id);
                    if (blocked && blocked.options === JSON.stringify(options)) {
                        errors[id] = blocked.message;
                        continue;
                    }
                    this.blocked.delete(id);
                    let panel = active.get(id);
                    if (!panel)
                        throw new Error("Panel ist nicht vorhanden");
                    if (!options || typeof options !== "object")
                        throw new Error("Ungültige Dock-Abmessungen");
                    if ("length" in options && panel.isHideable())
                        throw new Error("Automatisches Ausblenden muss für dieses Panel deaktiviert sein");
                    if ((("length" in options) && (!Number.isInteger(options.length) || options.length < 25 ||
                          options.length > 100 || !Number.isInteger(options.gap) || options.gap < 0 ||
                          options.gap > 100 || typeof options.reserve !== "boolean")) ||
                        (("radius" in options) && (!Number.isInteger(options.radius) || options.radius < 0 ||
                          options.radius > 50)) ||
                        ("zones" in options && !validZones(options.zones)) ||
                        ("groups" in options && !validGroups(options.groups)) ||
                        (!("length" in options) && !("radius" in options) && !("zones" in options) &&
                         !("groups" in options) &&
                         !("color" in options) && !("thickness" in options)))
                        throw new Error("Ungültige Dock-Abmessungen");
                    let record = this.records.get(id) || this.add(panel);
                    this.apply(record, options);
                } catch (error) {
                    this.remove(id);
                    errors[id] = String(error);
                    if (error.message === "Der Panel-Stil wurde extern geändert")
                        this.blocked.set(id, {options: JSON.stringify(options), message: String(error)});
                    global.logError("Cinnamon Customizer Dock: " + error);
                }
            }
            this.status({revision: config.revision, errors});
            return errors;
        } catch (error) {
            global.logError("Cinnamon Customizer Dock: " + error);
            for (let id of Array.from(this.records.keys()))
                this.remove(id);
            this.status({revision: "", errors: {"global": String(error)}});
            return {"global": String(error)};
        }
    }

    status(value) {
        let text = JSON.stringify(value);
        if (text !== this.lastStatus) {
            GLib.file_set_contents(STATUS_PATH, text);
            this.lastStatus = text;
        }
    }

    destroy() {
        this.dbus.unexport();
        if (this.previewWatch)
            Gio.bus_unwatch_name(this.previewWatch);
        if (PopupMenu.PopupMenu.prototype._calculatePosition === this.menuPosition)
            PopupMenu.PopupMenu.prototype._calculatePosition = this.originalMenuPosition;
        if (this.idle)
            GLib.source_remove(this.idle);
        this.monitor.disconnect(this.monitorId);
        this.monitor.cancel();
        for (let id of this.settingsIds)
            global.settings.disconnect(id);
        Main.layoutManager.disconnect(this.monitorsId);
        for (let id of Array.from(this.records.keys()))
            this.remove(id);
    }
}

function init() {}

function enable() {
    controller = new DockController();
}

function disable() {
    if (controller) {
        controller.destroy();
        controller = null;
    }
}
