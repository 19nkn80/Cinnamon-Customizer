const {Cinnamon, Clutter, Gio, GLib, St} = imports.gi;
const ByteArray = imports.byteArray;
const Main = imports.ui.main;
const PopupMenu = imports.ui.popupMenu;

const STATE_DIR = GLib.build_filenamev([GLib.get_user_state_dir(), "cinnamon-customizer"]);
const CONFIG_PATH = GLib.build_filenamev([STATE_DIR, "dock-layout.json"]);
const STATUS_PATH = GLib.build_filenamev([STATE_DIR, "dock-status.json"]);

let controller = null;

class DockController {
    constructor() {
        this.records = new Map();
        this.blocked = new Map();
        this.idle = 0;
        this.lastStatus = "";
        this.monitor = Gio.File.new_for_path(STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, null);
        this.monitorId = this.monitor.connect("changed", (_monitor, file, other) => {
            if ((file && file.get_basename() === "dock-layout.json") ||
                (other && other.get_basename() === "dock-layout.json"))
                this.schedule();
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
        let [ok, bytes] = GLib.file_get_contents(CONFIG_PATH);
        if (!ok)
            throw new Error("Dock-Konfiguration konnte nicht gelesen werden");
        let config = JSON.parse(ByteArray.toString(bytes));
        if (!config || typeof config.revision !== "string" ||
            !config.panels || Array.isArray(config.panels) || typeof config.panels !== "object")
            throw new Error("Ungültige Dock-Konfiguration");
        return config;
    }

    add(panel) {
        let record = {panel, allocationId: 0, destroyId: 0, styleId: 0, strut: null,
                      originalStyle: panel.actor.get_style(), appliedStyle: null, padding: null, geometry: false};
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
            record.panel.actor.disconnect(record.allocationId);
            record.panel.actor.disconnect(record.destroyId);
            record.panel.actor.disconnect(record.styleId);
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

    apply(record, config) {
        let panel = record.panel;
        if ("radius" in config) {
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
            let style = original + separator + ` border-radius: ${config.radius}px;`;
            if (config.radius > 0) {
                let inset = Math.min(config.radius, panel._getScaledPanelHeight() / (2 * global.ui_scale));
                let horizontal = panel.panelPosition === 0 || panel.panelPosition === 1;
                let sides = horizontal ? [[1, "right"], [3, "left"]] : [[0, "top"], [2, "bottom"]];
                for (let [index, side] of sides)
                    style += ` padding-${side}: ${Math.max(record.padding[index], inset)}px;`;
            }
            if (current !== style)
                panel.actor.set_style(style);
            record.appliedStyle = style;
        } else if (record.appliedStyle !== null) {
            if (panel.actor.get_style() === record.appliedStyle)
                panel.actor.set_style(record.originalStyle);
            record.appliedStyle = null;
            record.padding = null;
        }
        if (!("length" in config)) {
            if (record.geometry) {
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
        let thickness = panel._getScaledPanelHeight();
        let gap = config.gap * global.ui_scale;
        let span = horizontal ? monitor.width : monitor.height;
        let depth = horizontal ? monitor.height : monitor.width;
        let length = Math.round(span * config.length / 100);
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
        if (config.reserve) {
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
        if (panel.actor.width !== width || panel.actor.height !== height)
            panel.actor.set_size(width, height);
        if (panel.actor.x !== x || panel.actor.y !== y)
            panel.actor.set_position(x, y);
        panel._setClipRegion(false);
        panel._clearPanelBarriers();
        Main.layoutManager.updateChrome();
    }

    update() {
        let config;
        try {
            config = this.load();
            let panels = Main.panelManager.getPanels().filter(panel => panel);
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
                          options.radius > 50)) || (!("length" in options) && !("radius" in options)))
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
        } catch (error) {
            global.logError("Cinnamon Customizer Dock: " + error);
            for (let id of Array.from(this.records.keys()))
                this.remove(id);
            this.status({revision: "", errors: {"global": String(error)}});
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
