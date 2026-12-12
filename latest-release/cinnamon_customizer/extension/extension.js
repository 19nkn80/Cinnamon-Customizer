const {Cinnamon, Clutter, CMenu, Gio, GLib, Pango, St} = imports.gi;
const ByteArray = imports.byteArray;
const Main = imports.ui.main;
const PopupMenu = imports.ui.popupMenu;
const Tooltips = imports.ui.tooltips;

const STATE_DIR = GLib.build_filenamev([GLib.get_user_state_dir(), "cinnamon-customizer"]);
const CONFIG_PATH = GLib.build_filenamev([STATE_DIR, "dock-layout.json"]);
const STATUS_PATH = GLib.build_filenamev([STATE_DIR, "dock-status.json"]);
const MENU_PATH = GLib.build_filenamev([STATE_DIR, "menu-modes.json"]);
const MENU_SIZE_PATH = GLib.build_filenamev([STATE_DIR, "menu-sizes.json"]);
const MENU_COLUMNS_PATH = GLib.build_filenamev([STATE_DIR, "menu-columns.json"]);
const MENU_WIDTH = [440, 1200];
const MENU_HEIGHT = [300, 1000];
const DEFAULT_MENU_SIZE = {width: 614, height: 539};
const DEFAULT_MENU_COLUMNS = {sidebar: 60, categories: 190};
const MENU_COLUMN_LIMITS = {sidebar: [60, 260], categories: [100, 500]};
const MENU_APPLICATION_MIN_WIDTH = 80;
const ZONE_KEYS = {inset: [0, 200], spacing: [0, 40]};
const GROUP_KEYS = ["menu", "apps", "system", "buttons"];
const APP_CLASSES = ["grouped-window-list", "window-list", "panel-launchers"];

class ClassicMenu {
    constructor(applet, panelId, controller) {
        let initialSize = controller.menuSize(panelId);
        let initialColumns = controller.menuColumns(panelId);
        this.applet = applet;
        this.panelId = panelId;
        this.controller = controller;
        this.previousClick = applet.on_applet_clicked;
        this.previousOpen = applet.openMenu;
        this.category = null;
        this.menu = new PopupMenu.PopupMenu(applet.actor, applet._orientation);
        let calculatePosition = this.menu._calculatePosition.bind(this.menu);
        this.menu._calculatePosition = () => this.calculatePosition(calculatePosition);
        this.menu.actor.set_name("cinnamon-customizer-classic-menu");
        Main.uiGroup.add_actor(this.menu.actor);
        this.menu.actor.hide();
        this.orientationId = applet.connect("orientation-changed",
            (_applet, orientation) => {
                this.menu.setOrientation(orientation);
                this.updateHandle();
            });
        this.manager = new PopupMenu.PopupMenuManager(applet);
        this.manager.addMenu(this.menu);
        this.menu.box.set_style("padding: 12px;");
        this.menu.actor.set_clip_to_allocation(true);
        this.handle = new St.Button({name: "cinnamon-customizer-menu-resize",
                                     reactive: true, track_hover: true,
                                     can_focus: true, accessible_name: "Menügröße ziehen"});
        new Tooltips.Tooltip(this.handle, "Menügröße ziehen");
        this.handle.connect("button-press-event", (_actor, event) => this.startResize(event));
        this.handle.connect("motion-event", (_actor, event) => this.moveResize(event));
        this.handle.connect("button-release-event", (_actor, event) => this.endResize(event));
        this.handle.connect("enter-event", () => {
            global.set_cursor(this.resizeCursor());
            return Clutter.EVENT_PROPAGATE;
        });
        this.handle.connect("leave-event", () => {
            if (!this.drag)
                global.unset_cursor();
            return Clutter.EVENT_PROPAGATE;
        });
        this.menu.box.add_child(this.handle);
        this.body = new St.BoxLayout({vertical: false, y_expand: true});
        this.menu.box.add_child(this.body);
        this.updateHandle();
        this.setSize(initialSize);
        this.columnWidths = initialColumns;
        let search = new St.Entry({name: "menu-search-entry", hint_text: "Suchen …", can_focus: true,
                                   x_expand: true, track_hover: true, accessible_name: "Suchen"});
        search.set_secondary_icon(new St.Icon({icon_name: "edit-find-symbolic",
                                               style_class: "menu-search-entry-icon"}));
        this.search = search;
        this.sidebar = new St.BoxLayout({style_class: "menu-favorites-box", vertical: true,
                                         style: "width: 60px;"});
        this.body.add_child(this.sidebar);
        this.sourcePositionId = applet.actor.connect("notify::allocation", () => this.queuePosition());
        this.panelActor = this.menu.getPanel();
        this.panelPositionId = this.panelActor &&
            this.panelActor.connect("notify::allocation", () => this.queuePosition());
        this.body.add_child(this.makeColumnHandle("sidebar", 28));
        let favoritesScroll = new St.ScrollView({y_expand: true});
        favoritesScroll.set_policy(St.PolicyType.NEVER, St.PolicyType.EXTERNAL);
        favoritesScroll.set_clip_to_allocation(true);
        this.favorites = new St.BoxLayout({name: "cinnamon-customizer-favorites", vertical: true});
        favoritesScroll.add_actor(this.favorites);
        this.sidebar.add_child(favoritesScroll);
        let main = new St.BoxLayout({vertical: true, x_expand: true, style: "spacing: 8px;"});
        this.body.add_child(main);
        main.add_child(search);
        let columns = new St.BoxLayout({vertical: false, y_expand: true});
        main.add_child(columns);
        this.categoryScroll = new St.ScrollView({style: "width: 190px;", y_expand: true});
        this.categoryScroll.set_policy(St.PolicyType.NEVER, St.PolicyType.AUTOMATIC);
        this.categoryScroll.set_clip_to_allocation(true);
        this.categories = new St.BoxLayout({name: "cinnamon-customizer-categories", vertical: true});
        this.categoryScroll.add_actor(this.categories);
        columns.add_child(this.categoryScroll);
        columns.add_child(this.makeColumnHandle("categories", 30));
        this.appScroll = new St.ScrollView({style_class: "vfade", x_expand: true, y_expand: true});
        this.appScroll.set_policy(St.PolicyType.NEVER, St.PolicyType.AUTOMATIC);
        this.appScroll.set_clip_to_allocation(true);
        // Keep result content from changing the surrounding columns' preferred size.
        this.appScroll.set_size(1, 1);
        this.applications = new St.BoxLayout({name: "cinnamon-customizer-applications",
                                              vertical: true, x_expand: true});
        this.appScroll.add_actor(this.applications);
        columns.add_child(this.appScroll);
        this.body.connect("notify::allocation", () => this.updateColumnWidths());
        this.updateColumnWidths();
        search.clutter_text.connect("text-changed", () => this.renderApps());
        search.clutter_text.connect("activate", () => {
            if (this.results && this.results.length)
                this.results[0]();
        });
        this.menu.connect("open-state-changed", (_menu, open) => {
            if (open) {
                this.category = null;
                this.setSize(this.controller.menuSize(this.panelId));
                this.refresh();
                global.stage.set_key_focus(search.clutter_text);
            } else {
                this.cancelResize();
                this.cancelColumnResize();
                search.set_text("");
            }
        });
        this.click = () => this.menu.toggle();
        this.open = () => this.menu.open(false);
        applet.on_applet_clicked = this.click;
        applet.openMenu = this.open;
        this.keybinding = () => {
            if (!Main.overview.visible && !Main.expo.visible)
                this.menu.toggle();
        };
        this.bindKey();
        this.settingsId = applet.settings.connect("changed::overlay-key", () => this.bindKey());
    }

    updateHandle() {
        let top = this.applet._orientation === St.Side.BOTTOM;
        this.menu.box.set_child_at_index(this.handle, top ? 0 : -1);
        let vertical = top ? "top" : "bottom";
        let horizontal = this.applet._orientation === St.Side.RIGHT ? "left" : "right";
        this.handle.set_style(`min-width: 16px; min-height: 12px; padding: 0; ` +
                              `border-${vertical}: 1px solid rgba(128,128,128,0.65); ` +
                              `border-${horizontal}: 1px solid rgba(128,128,128,0.65);`);
        this.handle.set_x_align(this.applet._orientation === St.Side.RIGHT ?
                                Clutter.ActorAlign.START : Clutter.ActorAlign.END);
    }

    resizeCursor() {
        if (this.applet._orientation === St.Side.BOTTOM)
            return Cinnamon.Cursor.RESIZE_TOP_RIGHT;
        if (this.applet._orientation === St.Side.RIGHT)
            return Cinnamon.Cursor.RESIZE_BOTTOM_LEFT;
        return Cinnamon.Cursor.RESIZE_BOTTOM_RIGHT;
    }

    calculatePosition(original) {
        let [x, y] = original();
        if (this.applet._orientation !== St.Side.TOP && this.applet._orientation !== St.Side.BOTTOM)
            return [x, y];
        let button = this.sidebar && this.sidebar.get_last_child();
        let icon = button && button.get_child && button.get_child();
        if (!icon || !icon.mapped || !icon.width)
            return [x, y];
        let source = this.applet._applet_icon && this.applet._applet_icon.mapped ?
            this.applet._applet_icon : this.applet.actor;
        let [sourceX] = source.get_transformed_position();
        let [sourceWidth] = source.get_transformed_size();
        let [iconX] = icon.get_transformed_position();
        let [iconWidth] = icon.get_transformed_size();
        let [menuX] = this.menu.actor.get_transformed_position();
        let [, , menuWidth] = this.menu.actor.get_preferred_size();
        let monitor = Main.layoutManager.findMonitorForActor(this.applet.actor);
        let left = monitor.x, right = monitor.x + monitor.width;
        for (let panel of Main.panelManager.getPanelsInMonitor(monitor.index)) {
            if (!panel.getIsVisible())
                continue;
            if (panel.panelPosition === 2)
                left += panel.actor.width;
            else if (panel.panelPosition === 3)
                right -= panel.actor.width;
        }
        x = sourceX + sourceWidth / 2 - (iconX + iconWidth / 2 - menuX);
        return [Math.round(Math.max(left, Math.min(Math.max(left, right - menuWidth), x))), y];
    }

    queuePosition() {
        if (!this.menu.isOpen || this.positionIdle)
            return;
        this.positionIdle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this.positionIdle = 0;
            if (this.menu.isOpen)
                this.menu.actor.set_position(...this.menu._calculatePosition());
            return GLib.SOURCE_REMOVE;
        });
    }

    setSize(size) {
        this.size = {width: size.width, height: size.height};
        let monitor = Main.layoutManager.findMonitorForActor(this.applet.actor);
        let scale = global.ui_scale;
        let width = monitor.width, height = monitor.height;
        for (let panel of Main.panelManager.getPanelsInMonitor(monitor.index)) {
            if (!panel.getIsVisible())
                continue;
            if (panel.panelPosition === 0 || panel.panelPosition === 1)
                height -= panel.actor.height;
            else
                width -= panel.actor.width;
        }
        this.menu.actor.set_size(Math.min(size.width * scale, Math.max(1, width)),
                                 Math.min(size.height * scale, Math.max(1, height)));
    }

    startResize(event) {
        if (event.get_button() !== 1 || this.drag || this.columnDrag)
            return Clutter.EVENT_PROPAGATE;
        let [x, y] = event.get_coords();
        this.drag = {x, y, width: Math.round(this.menu.actor.width / global.ui_scale),
                     height: Math.round(this.menu.actor.height / global.ui_scale), device: event.get_device()};
        this.drag.device.grab(this.handle);
        return Clutter.EVENT_STOP;
    }

    moveResize(event) {
        if (!this.drag)
            return Clutter.EVENT_PROPAGATE;
        let [x, y] = event.get_coords();
        let dx = (x - this.drag.x) / global.ui_scale;
        let dy = (y - this.drag.y) / global.ui_scale;
        if (this.applet._orientation === St.Side.RIGHT)
            dx = -dx;
        if (this.applet._orientation === St.Side.BOTTOM)
            dy = -dy;
        this.setSize({
            width: Math.round(Math.max(MENU_WIDTH[0], Math.min(MENU_WIDTH[1], this.drag.width + dx))),
            height: Math.round(Math.max(MENU_HEIGHT[0], Math.min(MENU_HEIGHT[1], this.drag.height + dy))),
        });
        return Clutter.EVENT_STOP;
    }

    endResize(event) {
        if (!this.drag || event.get_button() !== 1)
            return Clutter.EVENT_PROPAGATE;
        this.moveResize(event);
        let previous = {width: this.drag.width, height: this.drag.height};
        this.cancelResize();
        try {
            this.controller.setMenuSize(this.panelId, this.size.width, this.size.height);
        } catch (error) {
            Main.notifyError("Cinnamon Customizer", `Menügröße konnte nicht gespeichert werden: ${error}`);
            this.setSize(previous);
        }
        return Clutter.EVENT_STOP;
    }

    cancelResize() {
        if (this.drag) {
            this.drag.device.ungrab();
            this.drag = null;
            global.unset_cursor();
        }
    }

    makeColumnHandle(key, width) {
        let label = key === "sidebar" ? "Favoritenspalte ziehen" : "Kategoriespalte ziehen";
        let handle = new St.Bin({name: `cinnamon-customizer-column-${key}`, reactive: true,
                                 track_hover: true, y_expand: true, x_fill: false, y_fill: false,
                                 x_align: St.Align.MIDDLE, y_align: St.Align.MIDDLE,
                                 accessible_name: label,
                                 style: `width: ${width}px;`});
        handle.set_child(new St.Widget({style: "width: 2px; height: 32px; background-color: rgba(128,128,128,0.35);"}));
        new Tooltips.Tooltip(handle, label);
        handle.connect("enter-event", () => {
            global.set_cursor(Cinnamon.Cursor.RESIZE_RIGHT);
            return Clutter.EVENT_PROPAGATE;
        });
        handle.connect("leave-event", () => {
            if (!this.columnDrag)
                global.unset_cursor();
            return Clutter.EVENT_PROPAGATE;
        });
        handle.connect("button-press-event", (_actor, event) => {
            if (event.get_button() !== 1 || this.drag || this.columnDrag || !this.appliedColumns)
                return Clutter.EVENT_PROPAGATE;
            let [x] = event.get_coords();
            this.columnDrag = {key, x, start: this.appliedColumns[key],
                               original: {...this.columnWidths}, device: event.get_device()};
            this.columnDrag.device.grab(handle);
            return Clutter.EVENT_STOP;
        });
        handle.connect("motion-event", (_actor, event) => this.moveColumnResize(key, event));
        handle.connect("button-release-event", (_actor, event) => {
            if (!this.columnDrag || this.columnDrag.key !== key || event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            this.moveColumnResize(key, event);
            let original = this.columnDrag.original;
            this.columnDrag.device.ungrab();
            this.columnDrag = null;
            global.unset_cursor();
            try {
                this.controller.setMenuColumns(this.panelId, this.columnWidths);
            } catch (error) {
                this.columnWidths = original;
                this.updateColumnWidths();
                Main.notifyError("Cinnamon Customizer", `Spaltenbreiten konnten nicht gespeichert werden: ${error}`);
            }
            return Clutter.EVENT_STOP;
        });
        return handle;
    }

    moveColumnResize(key, event) {
        if (!this.columnDrag || this.columnDrag.key !== key)
            return Clutter.EVENT_PROPAGATE;
        let [x] = event.get_coords();
        let delta = (x - this.columnDrag.x) / global.ui_scale;
        let available = Math.max(0, this.appScroll.width / global.ui_scale - MENU_APPLICATION_MIN_WIDTH);
        let current = this.appliedColumns[key];
        let [min, max] = MENU_COLUMN_LIMITS[key];
        this.columnWidths[key] = Math.round(Math.max(min, Math.min(max, current + available,
            this.columnDrag.start + delta)));
        this.updateColumnWidths();
        return Clutter.EVENT_STOP;
    }

    updateColumnWidths() {
        if (!this.categoryScroll || !this.body.width)
            return;
        let scale = global.ui_scale;
        let node = this.sidebar.get_theme_node();
        let overhead = (node.get_padding(St.Side.LEFT) + node.get_padding(St.Side.RIGHT) +
                        node.get_border_width(St.Side.LEFT) + node.get_border_width(St.Side.RIGHT)) / scale;
        let available = Math.floor(this.body.width / scale - overhead - 28 - 30 - MENU_APPLICATION_MIN_WIDTH);
        let sidebar = Math.max(MENU_COLUMN_LIMITS.sidebar[0],
                               Math.min(this.columnWidths.sidebar, available - MENU_COLUMN_LIMITS.categories[0]));
        let categories = Math.max(MENU_COLUMN_LIMITS.categories[0],
                                  Math.min(this.columnWidths.categories, available - sidebar));
        if (this.appliedColumns && this.appliedColumns.sidebar === sidebar &&
            this.appliedColumns.categories === categories)
            return;
        this.appliedColumns = {sidebar, categories};
        this.sidebar.set_style(`width: ${sidebar}px;`);
        this.categoryScroll.set_style(`width: ${categories}px;`);
    }

    cancelColumnResize() {
        if (this.columnDrag) {
            this.columnWidths = this.columnDrag.original;
            this.columnDrag.device.ungrab();
            this.columnDrag = null;
            this.updateColumnWidths();
            global.unset_cursor();
        }
    }

    bindKey() {
        Main.keybindingManager.addXletHotKey(this.applet, "overlay-key", this.applet.overlayKey, this.keybinding);
    }

    makeButton(label, callback, icon, kind = "application") {
        let iconOnly = kind === "favorite";
        let style = `menu-${kind === "category" ? "category" : iconOnly ? "favorites" : "application"}-button`;
        let button = new St.Button({style_class: style, reactive: true, x_expand: kind === "application",
                                    can_focus: true, track_hover: true, accessible_name: label});
        button.set_alignment(iconOnly ? St.Align.MIDDLE : St.Align.START, St.Align.MIDDLE);
        let row = new St.BoxLayout({vertical: false, style: "spacing: 6px;"});
        if (icon)
            row.add_child(new St.Icon({gicon: icon, icon_size: iconOnly ? 32 : 22}));
        if (!iconOnly) {
            let text = new St.Label({text: label, y_align: Clutter.ActorAlign.CENTER});
            text.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            row.add_child(text);
        } else {
            new Tooltips.Tooltip(button, label);
        }
        button.set_child(row);
        button.connect("clicked", callback);
        if (kind === "application") {
            button.connect("enter-event", () => button.set_style_class_name("menu-application-button-selected"));
            button.connect("leave-event", () => button.set_style_class_name(style));
        }
        return button;
    }

    refresh() {
        this.apps = this.applet._applicationsButtons.map(button => ({
            info: button.app.get_app_info(), categories: button.category,
        })).filter(item => item.info);
        let icons = new Map();
        let iter = Cinnamon.AppSystem.get_default().get_tree().get_root_directory().iter();
        let type;
        while ((type = iter.next()) !== CMenu.TreeItemType.INVALID) {
            if (type === CMenu.TreeItemType.DIRECTORY) {
                let directory = iter.get_directory();
                icons.set(directory.get_menu_id(), directory.get_icon());
            }
        }
        this.categories.destroy_all_children();
        let categories = this.applet._categoryButtons
            .filter(button => button.categoryId && icons.has(button.categoryId));
        categories.sort((a, b) => {
            let special = ["Preferences", "Administration"];
            let ai = special.indexOf(a.categoryId), bi = special.indexOf(b.categoryId);
            if (ai !== -1 || bi !== -1)
                return ai === -1 ? -1 : bi === -1 ? 1 : ai - bi;
            return a.name.localeCompare(b.name);
        });
        let groups = [["Alle Anwendungen", null, Gio.ThemedIcon.new("view-grid-symbolic")],
            ...categories.map(button => [button.name, button.categoryId, icons.get(button.categoryId)]),
            ["Orte", "places", Gio.ThemedIcon.new("folder")],
            ["Kürzlich verwendete Dateien", "recent", Gio.ThemedIcon.new("folder-recent")]];
        for (let [label, category, icon] of groups) {
            let select = () => {
                if (this.category === category)
                    return;
                this.category = category;
                for (let child of this.categories.get_children())
                    child.set_style_class_name("menu-category-button");
                button.set_style_class_name("menu-category-button-selected");
                this.renderApps();
            };
            let button = this.makeButton(label, select, icon, "category");
            button.connect("enter-event", select);
            if (category === this.category)
                button.set_style_class_name("menu-category-button-selected");
            this.categories.add_child(button);
        }
        this.favorites.destroy_all_children();
        let favoriteIds = global.settings.get_strv("favorite-apps");
        for (let id of favoriteIds) {
            let app = this.apps.map(item => item.info).find(item => item.get_id() === id);
            if (app)
                this.favorites.add_child(this.makeButton(app.get_display_name(), () => this.launch(app),
                    app.get_icon() || Gio.ThemedIcon.new("application-x-executable"), "favorite"));
        }
        while (this.sidebar.get_n_children() > 1)
            this.sidebar.get_last_child().destroy();
        this.sidebar.add_child(this.makeButton("Sperren", () => {
            new imports.misc.screenSaver.ScreenSaverProxy().LockRemote("");
            this.menu.close(false);
        }, Gio.ThemedIcon.new("system-lock-screen"), "favorite"));
        this.sidebar.add_child(this.makeButton("Abmelden", () => {
            new imports.misc.gnomeSession.SessionManager().LogoutRemote(0);
            this.menu.close(false);
        }, Gio.ThemedIcon.new("system-log-out"), "favorite"));
        let shutdown = this.makeButton("Beenden", () => {
            new imports.misc.gnomeSession.SessionManager().ShutdownRemote();
            this.menu.close(false);
        }, Gio.ThemedIcon.new("system-shutdown"), "favorite");
        shutdown.get_child().connect("notify::allocation", () => this.queuePosition());
        this.sidebar.add_child(shutdown);
        this.renderApps();
    }

    renderApps() {
        if (!this.apps)
            return;
        this.applications.destroy_all_children();
        this.results = [];
        let query = this.search.get_text().trim().toLocaleLowerCase();
        if (!query && this.category === "places") {
            for (let place of [...Main.placesManager.getDefaultPlaces(), ...Main.placesManager.getBookmarks()]) {
                let launch = () => {
                    try {
                        place.launch();
                        this.menu.close(false);
                    } catch (error) {
                        Main.notifyError("Cinnamon Customizer", String(error));
                    }
                };
                this.results.push(launch);
                this.applications.add_child(this.makeButton(place.name, launch, Gio.ThemedIcon.new("folder")));
            }
            return;
        }
        if (!query && this.category === "recent") {
            let privacy = new Gio.Settings({schema_id: "org.cinnamon.desktop.privacy"});
            let recent = privacy.get_boolean("remember-recent-files") ?
                this.applet.RecentManager._infosByTimestamp.filter(info => !info.name.startsWith(".")) : [];
            for (let file of recent) {
                let launch = () => {
                    try {
                        Gio.app_info_launch_default_for_uri(file.uri, global.create_app_launch_context());
                        this.menu.close(false);
                    } catch (error) {
                        Main.notifyError("Cinnamon Customizer", String(error));
                    }
                };
                this.results.push(launch);
                this.applications.add_child(this.makeButton(file.name, launch, Gio.ThemedIcon.new("text-x-generic")));
            }
            if (!recent.length)
                this.applications.add_child(new St.Label({text: "Keine zuletzt verwendeten Dateien"}));
            return;
        }
        for (let item of this.apps) {
            let app = item.info;
            if (query && !`${app.get_display_name()} ${app.get_description() || ""}`.toLocaleLowerCase().includes(query))
                continue;
            if (!query && this.category && !item.categories.includes(this.category))
                continue;
            let launch = () => this.launch(app);
            this.results.push(launch);
            this.applications.add_child(this.makeButton(app.get_display_name(), launch, app.get_icon()));
        }
    }

    launch(app) {
        try {
            if (!app.launch([], global.create_app_launch_context()))
                throw new Error("Die Anwendung konnte nicht gestartet werden.");
            this.menu.close(false);
        } catch (error) {
            Main.notifyError("Cinnamon Customizer", String(error));
        }
    }

    destroy(restore = true) {
        this.cancelResize();
        this.cancelColumnResize();
        if (this.positionIdle)
            GLib.source_remove(this.positionIdle);
        this.applet.actor.disconnect(this.sourcePositionId);
        if (this.panelPositionId && !this.panelActor.is_finalized())
            this.panelActor.disconnect(this.panelPositionId);
        this.applet.settings.disconnect(this.settingsId);
        this.applet.disconnect(this.orientationId);
        if (this.applet.on_applet_clicked === this.click)
            this.applet.on_applet_clicked = this.previousClick;
        if (this.applet.openMenu === this.open)
            this.applet.openMenu = this.previousOpen;
        if (restore)
            this.applet._updateKeybinding();
        this.manager.removeMenu(this.menu);
        this.menu.destroy();
    }
}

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
    <method name="SetMenuMode"><arg type="s" direction="in"/><arg type="b" direction="in"/><arg type="s" direction="out"/></method>
    <method name="SetMenuSize"><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="out"/></method>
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
        this.classicMenus = new Map();
        this.menuRetry = 0;
        this.configDirty = true;
        this.dbus = Gio.DBusExportedObject.wrapJSObject(PREVIEW_IFACE, this);
        this.dbus.export(Gio.DBus.session, "/org/Cinnamon/Customizer");
        this.monitor = Gio.File.new_for_path(STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, null);
        this.monitorId = this.monitor.connect("changed", (_monitor, file, other) => {
            if ([file, other].some(item => item && item.get_basename() === "menu-modes.json"))
                this.schedule();
            if ([file, other].some(item => item && item.get_basename() === "dock-layout.json")) {
                this.configDirty = true;
                this.schedule();
            }
        });
        this.settingsIds = [
            global.settings.connect("changed::panels-enabled", () => this.schedule()),
            global.settings.connect("changed::enabled-applets", () => this.schedule()),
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

    SetMenuModeAsync([panelId, enabled], invocation) {
        try {
            this.setClassicMenu(panelId, enabled);
            invocation.return_value(new GLib.Variant("(s)", [""]));
        } catch (error) {
            invocation.return_value(new GLib.Variant("(s)", [String(error)]));
        }
    }

    menuSizes() {
        if (!GLib.file_test(MENU_SIZE_PATH, GLib.FileTest.EXISTS))
            return {panels: {}};
        let [ok, bytes] = GLib.file_get_contents(MENU_SIZE_PATH);
        if (!ok)
            throw new Error("Menügrößen konnten nicht gelesen werden.");
        let config = JSON.parse(ByteArray.toString(bytes));
        if (!config || !config.panels || Array.isArray(config.panels) || typeof config.panels !== "object" ||
            Object.keys(config).length !== 1)
            throw new Error("Ungültige Menügrößen.");
        for (let [id, size] of Object.entries(config.panels)) {
            if (!/^[0-9]+$/.test(id) || !size || Array.isArray(size) || typeof size !== "object" ||
                Object.keys(size).length !== 2 ||
                !Number.isInteger(size.width) || size.width < MENU_WIDTH[0] || size.width > MENU_WIDTH[1] ||
                !Number.isInteger(size.height) || size.height < MENU_HEIGHT[0] || size.height > MENU_HEIGHT[1])
                throw new Error("Ungültige Menügrößen.");
        }
        return config;
    }

    menuSize(panelId) {
        return this.menuSizes().panels[panelId] || DEFAULT_MENU_SIZE;
    }

    menuColumns(panelId) {
        return {...(this.menuColumnConfig().panels[panelId] || DEFAULT_MENU_COLUMNS)};
    }

    menuColumnConfig() {
        if (!GLib.file_test(MENU_COLUMNS_PATH, GLib.FileTest.EXISTS))
            return {panels: {}};
        let [ok, bytes] = GLib.file_get_contents(MENU_COLUMNS_PATH);
        if (!ok)
            throw new Error("Spaltenbreiten konnten nicht gelesen werden.");
        let config = JSON.parse(ByteArray.toString(bytes));
        if (!config || !config.panels || Array.isArray(config.panels) || typeof config.panels !== "object" ||
            Object.keys(config).length !== 1)
            throw new Error("Ungültige Spaltenbreiten.");
        for (let [id, widths] of Object.entries(config.panels)) {
            if (!/^[0-9]+$/.test(id) || !widths || Array.isArray(widths) || typeof widths !== "object" ||
                Object.keys(widths).length !== 2 ||
                !Object.entries(MENU_COLUMN_LIMITS).every(([key, [min, max]]) =>
                    Number.isInteger(widths[key]) && widths[key] >= min && widths[key] <= max))
                throw new Error("Ungültige Spaltenbreiten.");
        }
        return config;
    }

    setMenuColumns(panelId, widths) {
        if (!/^[0-9]+$/.test(panelId) || !Main.panelManager.getPanels().some(p => String(p.panelId) === panelId) ||
            !widths || Object.keys(widths).length !== 2 ||
            !Object.entries(MENU_COLUMN_LIMITS).every(([key, [min, max]]) =>
                Number.isInteger(widths[key]) && widths[key] >= min && widths[key] <= max))
            throw new Error("Ungültige Spaltenbreiten oder Panel-ID.");
        let config = this.menuColumnConfig();
        config.panels[panelId] = {...widths};
        if (!GLib.file_set_contents(MENU_COLUMNS_PATH, JSON.stringify(config)))
            throw new Error("Spaltenbreiten konnten nicht gespeichert werden.");
    }

    setMenuSize(panelId, width, height) {
        if (!/^[0-9]+$/.test(panelId) || !Main.panelManager.getPanels().some(p => String(p.panelId) === panelId) ||
            !Number.isInteger(width) || width < MENU_WIDTH[0] || width > MENU_WIDTH[1] ||
            !Number.isInteger(height) || height < MENU_HEIGHT[0] || height > MENU_HEIGHT[1])
            throw new Error("Ungültige Menügröße oder Panel-ID.");
        let config = this.menuSizes();
        config.panels[panelId] = {width, height};
        if (!GLib.file_set_contents(MENU_SIZE_PATH, JSON.stringify(config)))
            throw new Error("Menügröße konnte nicht gespeichert werden.");
        let menu = this.classicMenus.get(panelId);
        if (menu) {
            menu.cancelResize();
            menu.setSize(config.panels[panelId]);
        }
    }

    SetMenuSizeAsync([panelId, width, height], invocation) {
        try {
            this.setMenuSize(panelId, width, height);
            invocation.return_value(new GLib.Variant("(s)", [""]));
        } catch (error) {
            invocation.return_value(new GLib.Variant("(s)", [String(error)]));
        }
    }

    setClassicMenu(panelId, enabled) {
        if (!/^[0-9]+$/.test(panelId))
            throw new Error("Ungültige Panel-ID.");
        let current = this.classicMenus.get(panelId);
        let matches = global.settings.get_strv("enabled-applets")
            .map(entry => entry.split(":"))
            .filter(parts => parts.length >= 5 && parts[0] === `panel${panelId}` && parts[3] === "menu@cinnamon.org");
        let applet = matches.length === 1 ?
            Main.AppletManager.get_object_for_uuid("menu@cinnamon.org", matches[0][4]) : null;
        if (current && (!enabled || current.applet !== applet)) {
            current.destroy(current.applet === applet);
            this.classicMenus.delete(panelId);
            current = null;
        }
        if (enabled && !current) {
            if (!applet)
                throw new Error("Das Cinnamon-Menü ist noch nicht verfügbar.");
            this.classicMenus.set(panelId, new ClassicMenu(applet, panelId, this));
        }
    }

    syncMenus() {
        let panels = {};
        if (GLib.file_test(MENU_PATH, GLib.FileTest.EXISTS)) {
            let [ok, bytes] = GLib.file_get_contents(MENU_PATH);
            if (!ok)
                throw new Error("Menü-Konfiguration konnte nicht gelesen werden.");
            let config = JSON.parse(ByteArray.toString(bytes));
            if (!config || !config.panels || Array.isArray(config.panels) || typeof config.panels !== "object")
                throw new Error("Ungültige Menü-Konfiguration.");
            panels = config.panels;
        }
        let retry = false;
        for (let id of new Set([...Object.keys(panels), ...this.classicMenus.keys()])) {
            try {
                if (!/^[0-9]+$/.test(id) || typeof panels[id] !== "boolean" && panels[id] !== undefined)
                    throw new Error("Ungültige Menü-Konfiguration.");
                this.setClassicMenu(id, panels[id] === true);
            } catch (error) {
                global.logError("Cinnamon Customizer Menü: " + error);
                retry = true;
            }
        }
        if (retry && !this.menuRetry) {
            this.menuRetry = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
                this.menuRetry = 0;
                this.schedule();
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
            this.syncMenus();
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
        if (this.menuRetry)
            GLib.source_remove(this.menuRetry);
        for (let menu of this.classicMenus.values())
            menu.destroy();
        this.classicMenus.clear();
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
