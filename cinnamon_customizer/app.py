"""GTK interface for live, reversible Cinnamon panel customization."""

import os
import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from .backend import PreviewManager
from .background import BackgroundManager, image_preview
from .dock import DockManager
from .menu import CLASSIC_MENU, STANDARD_MENU, MENU_HEIGHT, MENU_WIDTH, MenuManager
from .panels import AppletZoneManager, PanelSizeManager
from .system import BackgroundSettings, CinnamonSettings, reload_theme


ERRORS = (OSError, ValueError, RuntimeError, GLib.Error, subprocess.SubprocessError)
SAVE_DELAY_MS = 250


class Window(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="Cinnamon Customizer")
        self.set_default_size(560, 600)
        self.settings = CinnamonSettings()
        home = Path.home()
        data_home = os.environ.get("XDG_DATA_HOME") or str(home / ".local/share")
        data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
        state_home = os.environ.get("XDG_STATE_HOME") or str(home / ".local/state")
        self.last_folder_file = Path(data_home) / "cinnamon-customizer" / "last-folder"
        self.manager = PreviewManager(self.settings, reload_theme, home, data_home, data_dirs, state_home)
        self.panel_manager = PanelSizeManager(self.settings, self.manager.state_dir, self.manager.backup)
        self.applet_manager = AppletZoneManager(self.settings, self.manager.state_dir, self.manager.backup)
        config_home = os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")
        self.dock_manager = DockManager(self.settings, self.panel_manager, data_home,
                                        self.manager.state_dir, self.manager.backup)
        self.menu_manager = MenuManager(self.settings, self.manager.state_dir, self.manager.backup,
                                        home, config_home, self.dock_manager)
        self.loading = True
        self.pending = {}
        self.inflight = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cinnamon-preview")
        self.preview_values = {"panels": {}}
        self.preview_pending = False
        self.preview_active = False
        self.preview_version = 0
        self.dragging = set()
        self.dock_timer = None
        self.error_text = None
        self.closing = False
        self.closed = False
        self.reset_requested = False
        self.reset_error = None
        self.background_manager = None
        self.background_signal_ids = []

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.root = root
        self.set_child(root)
        self.notebook = Gtk.Notebook()
        self.notebook.set_vexpand(True)
        root.append(self.notebook)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.notebook.append_page(scroll, Gtk.Label(label="Panel&Dock"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_start=20, margin_end=20, margin_top=20, margin_bottom=20)
        scroll.set_child(box)
        self.theme_label = Gtk.Label(xalign=0)
        box.append(self.theme_label)
        box.append(Gtk.Label(
            label="Änderungen werden automatisch angewendet. Farbe und Deckkraft gelten für alle Panels.",
            xalign=0, wrap=True,
        ))

        color_row = Gtk.Box(spacing=12)
        color_label = Gtk.Label(label="Panel-Farbe", xalign=0, hexpand=True)
        color_row.append(color_label)
        self.color = Gtk.ColorButton()
        self.color.set_use_alpha(False)
        self.color.connect("color-set", self.schedule_theme)
        color_row.append(self.color)
        box.append(color_row)
        box.append(Gtk.Label(label="Hintergrund-Deckkraft (%)", xalign=0))
        self.opacity = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.opacity.set_digits(0)
        self.opacity.set_draw_value(True)
        self.opacity.connect("value-changed", self.schedule_theme)
        box.append(self.opacity)

        frame = Gtk.Frame(label="Ausgewähltes Panel")
        panel_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                            margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        frame.set_child(panel_box)
        box.append(frame)
        self.panel_selector = Gtk.ComboBoxText()
        self.panel_selector.connect("changed", self.update_selected_panel)
        panel_box.append(self.panel_selector)
        self.panel_size_label = Gtk.Label(xalign=0)
        panel_box.append(self.panel_size_label)
        self.panel_size = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 20, 60, 1)
        self.panel_size.set_digits(0)
        self.panel_size.set_draw_value(True)
        self.panel_size.connect("value-changed", self.schedule_panel_size)
        panel_box.append(self.panel_size)

        self.radius_label = Gtk.Label(label="Eckenrundung (logische Pixel)", xalign=0)
        panel_box.append(self.radius_label)
        self.radius = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 50, 1)
        self.radius.set_digits(0)
        self.radius.set_draw_value(True)
        self.radius.connect("value-changed", self.schedule_radius)
        panel_box.append(self.radius)

        panel_box.append(Gtk.Label(label="Dock-Länge (% der Bildschirmkante)", xalign=0))
        self.dock_length = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 25, 100, 1)
        self.dock_length.set_digits(0)
        self.dock_length.set_draw_value(True)
        self.dock_length.connect("value-changed", self.schedule_dock)
        panel_box.append(self.dock_length)
        panel_box.append(Gtk.Label(label="Abstand zur Bildschirmkante (logische Pixel)", xalign=0))
        self.dock_gap = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.dock_gap.set_digits(0)
        self.dock_gap.set_draw_value(True)
        self.dock_gap.connect("value-changed", self.schedule_dock)
        panel_box.append(self.dock_gap)
        panel_box.append(Gtk.Label(label="Applet-Ausrichtung (alle Applets dieses Panels)", xalign=0))
        zone_row = Gtk.Box(spacing=8, homogeneous=True)
        self.zone_buttons = {}
        for zone, label in (("left", "Linksbündig"), ("center", "Mittig"), ("right", "Rechtsbündig")):
            button = Gtk.ToggleButton(label=label)
            button.connect("clicked", self.align_applets, zone)
            self.zone_buttons[zone] = button
            zone_row.append(button)
        default_button = Gtk.Button(label="Standard")
        default_button.connect("clicked", self.reset_applets)
        zone_row.append(default_button)
        panel_box.append(zone_row)
        zone_frame = Gtk.Expander(label="Abstände der Gruppen")
        zone_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6)
        zone_frame.set_child(zone_box)
        panel_box.append(zone_frame)
        zone_box.append(Gtk.Label(
            label="Fensterliste/Starter | Systembereich (Netzwerk, Lautstärke, Uhr …) verschieben. "
                  "Unveränderte Werte bleiben beim Theme-Standard.",
            xalign=0, wrap=True))
        self.group_scales = {}
        self.zone_scales = {}
        for group, text, upper in (
                ("apps", "Fensterliste/Starter: Abstand davor", 200),
                ("system", "Systembereich: Abstand davor", 200),
                ("buttons", "Abstand zwischen den Fenster-Buttons", 40)):
            zone_box.append(Gtk.Label(label=f"{text} (logische Pixel)", xalign=0))
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, upper, 1)
            scale.set_digits(0)
            scale.set_draw_value(True)
            scale.connect("value-changed", self.schedule_groups, group)
            zone_box.append(scale)
            self.group_scales[group] = scale
        zone_box.append(Gtk.Label(label="Abstand zwischen den Symbolen (logische Pixel)", xalign=0))
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 40, 1)
        scale.set_digits(0)
        scale.set_draw_value(True)
        scale.connect("value-changed", self.schedule_zones)
        zone_box.append(scale)
        self.zone_scales[("all", "spacing")] = scale
        self.dock_reserve = Gtk.CheckButton(label="Platz für maximierte Fenster freihalten")
        self.dock_reserve.connect("toggled", self.schedule_dock)
        panel_box.append(self.dock_reserve)

        reset = Gtk.Button(label="Panel- und Dock-Änderungen zurücksetzen")
        reset.connect("clicked", self.reset_all)
        box.append(reset)

        menu_scroll = Gtk.ScrolledWindow()
        menu_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.notebook.append_page(menu_scroll, Gtk.Label(label="Classic Menu"))
        menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                           margin_start=20, margin_end=20, margin_top=20, margin_bottom=20)
        menu_scroll.set_child(menu_box)
        menu_box.append(Gtk.Label(label="Ausgewähltes Panel", xalign=0))
        self.menu_panel_selector = Gtk.ComboBoxText()
        self.menu_panel_selector.connect("changed", self.menu_panel_changed)
        menu_box.append(self.menu_panel_selector)
        self.menu_label = Gtk.Label(label="Menüvariante", xalign=0, wrap=True)
        menu_box.append(self.menu_label)
        switch_row = Gtk.Box(spacing=12)
        switch_row.append(Gtk.Label(label="Modern"))
        self.menu_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.menu_switch.connect("notify::active", self.change_menu)
        switch_row.append(self.menu_switch)
        switch_row.append(Gtk.Label(label="Klassisch"))
        menu_box.append(switch_row)
        menu_box.append(Gtk.Label(label="Klassisches Menü: Größe (logische Pixel)", xalign=0))
        size_row = Gtk.Box(spacing=24)
        width_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        width_box.append(Gtk.Label(label="Breite", xalign=0))
        self.menu_width = Gtk.SpinButton.new_with_range(*MENU_WIDTH, 1)
        self.menu_width.connect("value-changed", self.menu_size_edited)
        width_box.append(self.menu_width)
        size_row.append(width_box)
        height_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        height_box.append(Gtk.Label(label="Höhe", xalign=0))
        self.menu_height = Gtk.SpinButton.new_with_range(*MENU_HEIGHT, 1)
        self.menu_height.connect("value-changed", self.menu_size_edited)
        height_box.append(self.menu_height)
        size_row.append(height_box)
        self.menu_size_apply = Gtk.Button(label="Übernehmen", valign=Gtk.Align.END)
        self.menu_size_apply.connect("clicked", self.apply_menu_size)
        size_row.append(self.menu_size_apply)
        menu_box.append(size_row)
        self.menu_size_dirty = False
        self.menu_size_panel = None
        menu_box.append(Gtk.Label(label="Menü: Abstand zum Rand (logische Pixel)", xalign=0))
        menu_spacing = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 200, 1)
        menu_spacing.set_digits(0)
        menu_spacing.set_draw_value(True)
        menu_spacing.connect("value-changed", self.schedule_groups, "menu")
        menu_box.append(menu_spacing)
        self.group_scales["menu"] = menu_spacing
        for scale in (self.opacity, self.panel_size, self.radius, self.dock_length, self.dock_gap,
                      *self.zone_scales.values(), *self.group_scales.values()):
            controllers = scale.observe_controllers()
            for index in range(controllers.get_n_items()):
                controller = controllers.get_item(index)
                if isinstance(controller, Gtk.GestureDrag):
                    controller.connect("drag-begin", self.slider_begin, scale)
                    controller.connect("drag-end", self.slider_end, scale)
                    controller.connect("cancel", self.slider_cancel, scale)

        background_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                 margin_start=20, margin_end=20, margin_top=20, margin_bottom=20)
        self.notebook.append_page(background_box, Gtk.Label(label="Desktop Hintergrund"))
        title = Gtk.Label(label="Aktueller Hintergrund", xalign=0)
        title.add_css_class("heading")
        background_box.append(title)
        self.background_current = Gtk.Label(xalign=0, wrap=True)
        background_box.append(self.background_current)
        self.background_preview = Gtk.Image()
        self.background_preview.set_pixel_size(200)
        self.background_preview.set_size_request(400, 200)
        self.background_preview.set_halign(Gtk.Align.START)
        background_box.append(self.background_preview)
        title = Gtk.Label(label="Ausgewähltes Bild", xalign=0)
        title.add_css_class("heading")
        background_box.append(title)
        self.selected_preview = Gtk.Image()
        self.selected_preview.set_pixel_size(200)
        self.selected_preview.set_size_request(400, 200)
        self.selected_preview.set_halign(Gtk.Align.START)
        background_box.append(self.selected_preview)
        title = Gtk.Label(label="Eigene Bilder (Kopien; Originaldateien bleiben erhalten)", xalign=0, wrap=True)
        title.add_css_class("heading")
        background_box.append(title)
        self.background_list = Gtk.ListBox()
        self.background_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.background_list.add_css_class("boxed-list")
        self.background_list.connect("row-selected", self.update_background_buttons)
        list_scroll = Gtk.ScrolledWindow(vexpand=True, min_content_height=120)
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_child(self.background_list)
        background_box.append(list_scroll)
        background_buttons = Gtk.Box(spacing=8)
        background_box.append(background_buttons)
        self.background_add = Gtk.Button(label="Bilder hinzufügen")
        self.background_add.connect("clicked", self.add_background)
        background_buttons.append(self.background_add)
        self.background_add_folder = Gtk.Button(label="Ordner hinzufügen")
        self.background_add_folder.connect("clicked", self.add_background_folder)
        background_buttons.append(self.background_add_folder)
        self.background_apply = Gtk.Button(label="Als Hintergrund verwenden")
        self.background_apply.connect("clicked", self.apply_background)
        background_buttons.append(self.background_apply)
        self.background_remove = Gtk.Button(label="Entfernen")
        self.background_remove.connect("clicked", self.remove_background)
        background_buttons.append(self.background_remove)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.set_margin_start(20)
        self.status.set_margin_end(20)
        self.status.set_margin_bottom(12)
        root.append(self.status)
        try:
            background_settings = BackgroundSettings()
            self.background_manager = BackgroundManager(background_settings, data_home, self.manager.backup)
            for settings, key in ((background_settings.background, "picture-uri"),
                                  (background_settings.background, "picture-options"),
                                  (background_settings.slideshow, "slideshow-enabled")):
                handler = settings.connect(f"changed::{key}", self.refresh_current_background)
                self.background_signal_ids.append((settings, handler))
            self.refresh_backgrounds()
            self.refresh_current_background()
        except ERRORS as error:
            self.background_add.set_sensitive(False)
            self.background_add_folder.set_sensitive(False)
            self.background_apply.set_sensitive(False)
            self.background_remove.set_sensitive(False)
            self.background_current.set_text("Hintergrundverwaltung nicht verfügbar.")
            self.show_error(f"Fehler: {error}")
        self.settings_signal_ids = []
        for settings, key, callback in (
                (self.settings.settings, "name", self.update_theme),
                (self.settings.panel_settings, "panels-enabled", self.update_panels),
                (self.settings.panel_settings, "enabled-applets", self.update_selected_panel),
                (self.settings.panel_settings, "panels-height", self.update_current_size)):
            handler = settings.connect(f"changed::{key}", self.settings_changed, callback)
            self.settings_signal_ids.append((settings, handler))
        self.manager.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.menu_size_monitor = Gio.File.new_for_path(str(self.manager.state_dir)).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.menu_size_monitor.connect("changed", self.menu_size_changed)
        self.update_theme()
        self.load_theme_controls()
        self.update_panels()
        self.loading = False
        self.connect("close-request", self.on_close)
        self.connect("destroy", self.finish_window)

    def settings_changed(self, _settings, _key, callback):
        def update():
            if not self.closed:
                callback()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(update)

    def disconnect_background(self, *_args):
        for settings, handler in self.background_signal_ids:
            settings.disconnect(handler)
        self.background_signal_ids.clear()

    def finish_window(self, *_args):
        if self.closed:
            return
        self.closed = True
        self.cancel_all()
        self.disconnect_background()
        self.menu_size_monitor.cancel()
        for settings, handler in self.settings_signal_ids:
            settings.disconnect(handler)
        self.settings_signal_ids.clear()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def refresh_current_background(self, *_args):
        if self.background_manager is None:
            return
        settings = self.background_manager.settings
        uri = settings.picture_uri()
        slideshow = " (Diashow aktiv)" if settings.slideshow_enabled() else ""
        if not uri or settings.picture_options() == "none":
            self.background_current.set_text("Einfarbig" + slideshow)
            self.background_preview.clear()
            return
        file = Gio.File.new_for_uri(uri)
        path = file.get_path()
        self.background_current.set_text((path or uri) + slideshow)
        try:
            if path is None:
                raise ValueError("Keine lokale Bilddatei")
            self.background_preview.set_from_pixbuf(image_preview(path, 400, 200))
        except (GLib.Error, OSError, ValueError) as error:
            self.background_preview.clear()
            self.background_current.set_text((path or uri) + slideshow + f"\nVorschau nicht verfügbar: {error}")

    def refresh_backgrounds(self, selected=None):
        while row := self.background_list.get_first_child():
            self.background_list.remove(row)
        selected_row = None
        for path in self.background_manager.images():
            row = Gtk.ListBoxRow()
            row.image_path = path
            content = Gtk.Box(spacing=12, margin_start=6, margin_end=6, margin_top=6, margin_bottom=6)
            try:
                image = Gtk.Image.new_from_pixbuf(image_preview(path))
            except GLib.Error as error:
                image = Gtk.Image.new_from_icon_name("image-missing")
                image.set_icon_size(Gtk.IconSize.LARGE)
                self.show_error(f"Bildvorschau nicht verfügbar ({path.name[33:]}): {error}")
            content.append(image)
            content.append(Gtk.Label(label=path.name[33:], xalign=0, wrap=True, hexpand=True))
            row.set_child(content)
            self.background_list.append(row)
            if path == selected:
                selected_row = row
        if selected_row:
            self.background_list.select_row(selected_row)
        self.update_background_buttons()

    def update_background_buttons(self, *_args):
        selected = self.background_manager is not None and self.background_list.get_selected_row() is not None
        self.background_apply.set_sensitive(selected)
        self.selected_preview.clear()
        if selected:
            try:
                self.selected_preview.set_from_pixbuf(
                    image_preview(self.background_list.get_selected_row().image_path, 400, 200))
            except GLib.Error:
                pass
        self.background_remove.set_sensitive(selected)

    def confirm(self, message, callback):
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, destroy_with_parent=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO, text=message,
        )
        def response(dialog, response_id):
            dialog.destroy()
            callback(response_id == Gtk.ResponseType.YES)

        dialog.connect("response", response)
        dialog.present()

    def remember_folder(self, folder):
        try:
            self.last_folder_file.parent.mkdir(parents=True, exist_ok=True)
            self.last_folder_file.write_text(str(folder))
        except OSError:
            pass

    def background_dialog(self, title, label):
        dialog = Gtk.FileDialog(title=title, accept_label=label)
        image_filter = Gtk.FileFilter()
        image_filter.set_name("Bilder")
        image_filter.add_pixbuf_formats()
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(image_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(image_filter)
        try:
            folder = Path(self.last_folder_file.read_text().strip())
            if folder.is_dir():
                dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))
        except OSError:
            pass
        return dialog

    def add_background_paths(self, paths, folder):
        self.error_text = None
        self.remember_folder(folder)
        added, failed = [], []
        for path in paths:
            try:
                added.append(self.background_manager.add(path))
            except (*ERRORS, GLib.Error) as error:
                failed.append(f"{Path(path).name}: {getattr(error, 'message', error)}")
        if added:
            self.refresh_backgrounds(added[-1])
        if failed and not added:
            self.show_error("Fehler: " + failed[0])
        elif failed:
            self.show_status(f"{len(added)} Bilder hinzugefügt, {len(failed)} übersprungen.")
        elif added:
            self.show_status("Bildkopie hinzugefügt." if len(added) == 1 else f"{len(added)} Bildkopien hinzugefügt.")
        else:
            self.show_status("Keine Bilder gefunden.")

    def add_background(self, *_args):
        dialog = self.background_dialog("Bilder hinzufügen", "Hinzufügen")

        def response(dialog, result):
            try:
                files = list(dialog.open_multiple_finish(result))
                paths = [f.get_path() for f in files if f.get_path()]
                if not paths:
                    raise ValueError("Bitte lokale Bilddateien auswählen.")
                self.add_background_paths(paths, Path(paths[0]).parent)
            except GLib.Error as error:
                if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.show_error(f"Fehler: {error.message}")
            except ERRORS as error:
                self.show_error(f"Fehler: {error}")

        dialog.open_multiple(self, None, response)

    def add_background_folder(self, *_args):
        dialog = self.background_dialog("Ordner hinzufügen", "Ordner wählen")

        def response(dialog, result):
            try:
                folder = dialog.select_folder_finish(result).get_path()
                if folder is None:
                    raise ValueError("Bitte einen lokalen Ordner auswählen.")
                folder = Path(folder)
                paths = sorted(p for p in folder.iterdir() if p.is_file())
                self.add_background_paths(paths, folder)
            except GLib.Error as error:
                if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.show_error(f"Fehler: {error.message}")
            except (*ERRORS, OSError) as error:
                self.show_error(f"Fehler: {error}")

        dialog.select_folder(self, None, response)

    def apply_background(self, *_args):
        row = self.background_list.get_selected_row()
        if row is None:
            return
        path = row.image_path

        def apply(confirmed):
            if not confirmed:
                return
            try:
                self.error_text = None
                self.background_manager.apply(path, stop_slideshow=stop)
                self.show_status("Hintergrundbild angewendet.")
            except ERRORS as error:
                self.show_error(f"Fehler: {error}")

        try:
            stop = self.background_manager.settings.slideshow_enabled()
            if stop:
                self.confirm("Die Diashow ist aktiv. Soll sie für dieses Hintergrundbild beendet werden?", apply)
            else:
                apply(True)
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")

    def remove_background(self, *_args):
        row = self.background_list.get_selected_row()
        if row is None:
            return
        path = row.image_path

        def remove(confirmed):
            if not confirmed:
                return
            try:
                self.error_text = None
                self.background_manager.remove(path, clear_active=active)
                self.refresh_backgrounds()
                self.show_status("Bildkopie entfernt; die Originaldatei bleibt erhalten.")
            except ERRORS as error:
                self.show_error(f"Fehler: {error}")

        try:
            active = self.background_manager.is_active(path)
            message = (f"Die Bildkopie „{path.name[33:]}“ endgültig entfernen?"
                       if not active else
                       f"Die aktive Bildkopie „{path.name[33:]}“ entfernen und zu einem "
                       "einfarbigen Hintergrund wechseln? Eine aktive Diashow wird beendet.")
            self.confirm(message, remove)
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")

    def show_status(self, message):
        if self.error_text is None:
            self.status.set_text(message)

    def show_error(self, message):
        self.error_text = message
        self.status.set_text(message)

    def update_theme(self, *_args):
        name = self.settings.get_theme()
        self.theme_label.set_text(f"Aktives Cinnamon-Theme: {name or 'Standard'}")

    def load_theme_controls(self):
        try:
            values = self.manager.values() or ("#1d1d21", 85)
            rgba = Gdk.RGBA()
            if not rgba.parse(values[0]):
                raise ValueError("Die gespeicherte Panel-Farbe ist ungültig.")
            self.color.set_rgba(rgba)
            self.opacity.set_value(values[1])
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")

    def update_panels(self, *_args):
        previous_loading = self.loading
        self.loading = True
        selected = self.panel_selector.get_active_id()
        self.panel_selector.remove_all()
        self.menu_panel_selector.remove_all()
        try:
            panels = self.panel_manager.panels()
            positions = {"top": "oben", "bottom": "unten", "left": "links", "right": "rechts"}
            for panel_id, monitor, position in panels:
                label = f"Panel {panel_id} – Monitor {monitor}, {positions[position]}"
                self.panel_selector.append(panel_id, label)
                self.menu_panel_selector.append(panel_id, label)
            if selected in {panel[0] for panel in panels}:
                self.panel_selector.set_active_id(selected)
            elif panels:
                self.panel_selector.set_active(0)
            else:
                self.show_status("Keine Panels gefunden.")
            self.update_selected_panel()
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
        finally:
            self.loading = previous_loading

    def update_selected_panel(self, *_args):
        previous_loading = self.loading
        self.loading = True
        try:
            panel_id = self.panel_selector.get_active_id()
            if panel_id is not None:
                self.menu_panel_selector.set_active_id(panel_id)
            else:
                self.menu_panel_selector.set_active(-1)
            enabled = panel_id is not None
            for widget in (self.panel_size, self.radius, self.dock_length, self.dock_gap, self.dock_reserve,
                           *self.zone_scales.values(), *self.group_scales.values()):
                widget.set_sensitive(enabled)
            if not enabled:
                self.panel_size_label.set_text("Kein Panel ausgewählt.")
                self.menu_switch.set_sensitive(False)
                self.menu_width.set_sensitive(False)
                self.menu_height.set_sensitive(False)
                self.menu_size_apply.set_sensitive(False)
                return
            self.update_menu(panel_id)
            if self.menu_size_panel != panel_id:
                self.menu_size_panel = panel_id
                self.menu_size_dirty = False
            self.update_menu_size(panel_id)
            self.update_current_size()
            pending_size = self.pending_value(("size", panel_id))
            if pending_size is not None:
                self.panel_size.set_value(pending_size)
            options = self.dock_manager.config()["panels"].get(panel_id, {})
            pending_radius = self.pending_value(("radius", panel_id))
            radius = pending_radius if pending_radius is not None else options.get("radius", 12)
            self.radius.set_value(radius)
            self.radius_label.set_text(
                "Eckenrundung (logische Pixel)" if pending_radius is not None or "radius" in options
                else "Eckenrundung (Theme-Standard; Regler bewegen)"
            )
            pending_dock = self.pending_value(("dock", panel_id))
            length, gap, reserve = pending_dock if pending_dock is not None else (
                options.get("length", 100), options.get("gap", 0), options.get("reserve", True))
            self.dock_length.set_value(length)
            self.dock_gap.set_value(gap)
            self.dock_reserve.set_active(reserve)
            zones = self.pending_value(("zones", panel_id)) or options.get("zones", {})
            self.zone_scales[("all", "spacing")].set_value(
                max((values.get("spacing", 0) for values in zones.values()), default=0))
            groups = self.pending_value(("groups", panel_id)) or options.get("groups", {})
            for group, scale in self.group_scales.items():
                scale.set_value(groups.get(group, 6 if group == "buttons" else 0))
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
            for widget in (self.panel_size, self.radius, self.dock_length, self.dock_gap, self.dock_reserve,
                           *self.zone_scales.values(), *self.group_scales.values()):
                widget.set_sensitive(False)
        finally:
            self.loading = previous_loading

    def update_zone_buttons(self, panel_id):
        try:
            current = self.applet_manager.zone(panel_id)
        except ERRORS as error:
            current = None
            self.show_error(f"Fehler: {error}")
        previous_loading = self.loading
        self.loading = True
        for zone, button in self.zone_buttons.items():
            button.set_active(zone == current)
        self.loading = previous_loading

    def update_menu(self, panel_id):
        try:
            current = self.menu_manager.current(panel_id)
        except RuntimeError as error:
            self.menu_switch.set_sensitive(False)
            self.menu_label.set_text(str(error))
        else:
            self.menu_label.set_text("Menüvariante")
            self.menu_switch.set_active(current == CLASSIC_MENU)
            self.menu_switch.set_sensitive(True)

    def menu_panel_changed(self, selector):
        if not self.loading:
            panel_id = selector.get_active_id()
            if panel_id is not None:
                self.panel_selector.set_active_id(panel_id)

    def change_menu(self, selector, _param):
        panel_id = self.panel_selector.get_active_id()
        target = CLASSIC_MENU if selector.get_active() else STANDARD_MENU
        if self.loading or panel_id is None:
            return
        if self.inflight is not None or self.pending or self.dock_timer is not None:
            self.show_error("Bitte warten, bis die laufende Panel-Änderung abgeschlossen ist.")
            previous_loading = self.loading
            self.loading = True
            self.update_menu(panel_id)
            self.loading = previous_loading
            return
        self.error_text = None
        self.root.set_sensitive(False)
        self.show_status("Menü wird gewechselt …")
        self.inflight = (("menu", panel_id), target)
        future = self.executor.submit(self.switch_menu, panel_id, target)
        future.add_done_callback(lambda result: GLib.idle_add(self.menu_finished, result))

    def update_menu_size(self, panel_id):
        enabled = self.menu_switch.get_sensitive()
        for widget in (self.menu_width, self.menu_height, self.menu_size_apply):
            widget.set_sensitive(enabled)
        if enabled and not self.menu_size_dirty:
            width, height = self.menu_manager.size(panel_id)
            self.menu_width.set_value(width)
            self.menu_height.set_value(height)

    def menu_size_edited(self, *_args):
        if not self.loading:
            self.menu_size_dirty = True

    def menu_size_changed(self, _monitor, file, other, _event):
        if not any(item and item.get_basename() == self.menu_manager.size_file.name for item in (file, other)):
            return
        if self.closed or self.menu_size_dirty:
            return
        panel_id = self.panel_selector.get_active_id()
        if panel_id is not None:
            previous = self.loading
            self.loading = True
            try:
                self.update_menu_size(panel_id)
            except ERRORS as error:
                self.show_error(f"Menügröße konnte nicht gelesen werden: {error}")
            finally:
                self.loading = previous

    def apply_menu_size(self, _button):
        panel_id = self.panel_selector.get_active_id()
        if panel_id is None:
            return
        if self.inflight is not None or self.pending or self.dock_timer is not None:
            self.show_error("Bitte warten, bis die laufende Panel-Änderung abgeschlossen ist.")
            return
        width, height = self.menu_width.get_value_as_int(), self.menu_height.get_value_as_int()
        self.root.set_sensitive(False)
        self.inflight = (("menu-size", panel_id), (width, height))
        self.show_status("Menügröße wird gespeichert …")
        future = self.executor.submit(self.menu_manager.set_size, panel_id, width, height)
        future.add_done_callback(lambda result: GLib.idle_add(self.menu_size_finished, result))

    def menu_size_finished(self, future):
        self.inflight = None
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            future.result()
        except Exception as error:
            self.show_error(f"Menügröße konnte nicht gespeichert werden: {error}")
        else:
            self.menu_size_dirty = False
            self.show_status("Menügröße gespeichert.")
        if self.reset_requested:
            self.perform_reset()
        else:
            self.root.set_sensitive(True)
            self.update_selected_panel()
            self.dispatch()
            self.maybe_finish_close()
        return GLib.SOURCE_REMOVE

    def switch_menu(self, panel_id, target):
        self.menu_manager.switch(panel_id, target)

    def menu_finished(self, future):
        self.inflight = None
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            future.result()
        except Exception as error:
            self.show_error(f"Menüwechsel fehlgeschlagen: {error}")
        else:
            self.show_status("Menü gewechselt; Einstellungen beider Menüs bleiben gespeichert.")
        if self.reset_requested:
            self.perform_reset()
        else:
            self.root.set_sensitive(True)
            self.update_selected_panel()
            self.dispatch()
            self.maybe_finish_close()
        return GLib.SOURCE_REMOVE

    def align_applets(self, button, zone):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        try:
            self.error_text = None
            self.applet_manager.apply(panel_id, zone)
            self.show_status(f"Panel {panel_id}: Applets ausgerichtet.")
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
        self.update_zone_buttons(panel_id)

    def reset_applets(self, _button):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        try:
            self.error_text = None
            self.applet_manager.reset(panel_id)
            self.show_status(f"Panel {panel_id}: Applet-Anordnung auf Standard gesetzt.")
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
        self.update_zone_buttons(panel_id)

    def update_current_size(self, *_args):
        panel_id = self.panel_selector.get_active_id()
        if panel_id is None:
            return
        try:
            panels = {item[0]: item for item in self.panel_manager.panels()}
            if panel_id not in panels:
                raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
            dimension = "Höhe" if panels[panel_id][2] in ("top", "bottom") else "Breite"
            size = self.panel_manager.size(panel_id)
            self.update_zone_buttons(panel_id)
            self.panel_size_label.set_text(f"Panel-{dimension} (aktuell: {size}; logische Pixel, Bereich: 20–60)")
            if self.pending_value(("size", panel_id)) is None:
                previous_loading = self.loading
                self.loading = True
                self.panel_size.set_value(max(20, min(60, size)))
                self.loading = previous_loading
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")

    def pending_value(self, key):
        if key in self.pending:
            return self.pending[key][2]
        if self.inflight is not None and self.inflight[0] == key:
            return self.inflight[1]
        return None

    def slider_begin(self, _gesture, _x, _y, scale):
        self.dragging.add(scale)

    def slider_end(self, _gesture, _x, _y, scale):
        self.dragging.discard(scale)
        self.dispatch()

    def slider_cancel(self, _gesture, _sequence, scale):
        self.dragging.discard(scale)
        self.dispatch()

    def queue(self, key, action, value, message, dock=False):
        if self.loading:
            return
        self.error_text = None
        self.show_status("Änderung wird angewendet …")

        def ready():
            if self.dragging:
                return GLib.SOURCE_CONTINUE
            _timer, latest_action, latest_value, latest_message, latest_dock = self.pending[key]
            self.pending[key] = (None, latest_action, latest_value, latest_message, latest_dock)
            self.dispatch()
            return GLib.SOURCE_REMOVE

        old = self.pending.get(key)
        if old is not None and old[0] is not None:
            GLib.source_remove(old[0])
        timer = GLib.timeout_add(SAVE_DELAY_MS, ready)
        self.pending[key] = (timer, action, value, message, dock)
        kind, panel_id = key
        if kind == "theme":
            self.preview_values.update(color=value[0], opacity=value[1])
        else:
            options = self.preview_values["panels"].setdefault(panel_id, {})
            if kind == "size":
                options["thickness"] = value
            elif kind == "radius":
                options["radius"] = value
            elif kind in ("zones", "groups"):
                options[kind] = copy.deepcopy(value)
            else:
                options.update(zip(("length", "gap", "reserve"), value))
        self.preview_pending = True
        self.preview_active = True
        self.preview_version += 1
        self.dispatch()

    def dispatch(self):
        if self.inflight is not None or self.reset_requested:
            return
        if self.preview_pending:
            self.preview_pending = False
            values = copy.deepcopy(self.preview_values)
            self.inflight = (("preview", None), None)
            future = self.executor.submit(self.dock_manager.preview, values)
            future.add_done_callback(lambda result: GLib.idle_add(self.preview_finished, result, "", False))
            return
        if self.dragging:
            return
        for key, (timer, action, value, message, dock) in self.pending.items():
            if timer is None:
                del self.pending[key]
                self.inflight = (key, value)
                future = self.executor.submit(action)
                future.add_done_callback(
                    lambda result: GLib.idle_add(self.preview_finished, result, message, dock))
                return
        if not self.pending and self.preview_active:
            version = self.preview_version
            self.inflight = (("clear-preview", None), None)
            future = self.executor.submit(self.dock_manager.clear_preview)
            future.add_done_callback(lambda result: GLib.idle_add(self.preview_cleared, result, version))

    def preview_cleared(self, future, version):
        if version == self.preview_version:
            self.preview_active = False
            self.preview_values = {"panels": {}}
        return self.preview_finished(future, "", False)

    def preview_finished(self, future, message, dock):
        self.inflight = None
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            result = future.result()
        except Exception as error:
            self.show_error(f"Fehler: {error}")
            if self.reset_requested:
                self.reset_error = str(error)
        else:
            if dock:
                self.wait_for_dock(result, message)
            elif message:
                self.show_status(message)
        if self.reset_requested:
            self.perform_reset()
        else:
            self.dispatch()
            self.maybe_finish_close()
        return GLib.SOURCE_REMOVE

    def schedule_theme(self, *_args):
        if self.loading:
            return
        rgba = self.color.get_rgba()
        color = "#{:02x}{:02x}{:02x}".format(
            round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))
        opacity = round(self.opacity.get_value())

        self.queue(("theme", None), lambda: self.manager.apply(color, opacity), (color, opacity),
                   "Panel-Farbe und Deckkraft angewendet.")

    def schedule_panel_size(self, *_args):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        size = round(self.panel_size.get_value())

        self.queue(("size", panel_id), lambda: self.panel_manager.apply(panel_id, size), size,
                   f"Panel {panel_id}: Größe angewendet.")

    def schedule_radius(self, *_args):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        radius = round(self.radius.get_value())
        self.radius_label.set_text("Eckenrundung (logische Pixel)")

        self.queue(("radius", panel_id), lambda: self.dock_manager.apply_radius(panel_id, radius), radius,
                   f"Panel {panel_id}: Eckenrundung angewendet.", dock=True)

    def schedule_zones(self, scale):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        try:
            zones = copy.deepcopy(self.pending_value(("zones", panel_id))
                                  or self.dock_manager.config()["panels"].get(panel_id, {}).get("zones", {}))
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
            return
        spacing = round(scale.get_value())
        for zone in ("left", "center", "right"):
            zones.setdefault(zone, {})["spacing"] = spacing

        self.queue(("zones", panel_id), lambda: self.dock_manager.apply_zones(panel_id, zones), zones,
                   f"Panel {panel_id}: Symbolabstand angewendet.", dock=True)

    def schedule_groups(self, scale, group):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        try:
            groups = dict(self.pending_value(("groups", panel_id))
                          or self.dock_manager.config()["panels"].get(panel_id, {}).get("groups", {}))
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
            return
        groups[group] = round(scale.get_value())

        self.queue(("groups", panel_id), lambda: self.dock_manager.apply_groups(panel_id, groups), groups,
                   f"Panel {panel_id}: Gruppen-Abstände angewendet.", dock=True)

    def schedule_dock(self, *_args):
        panel_id = self.panel_selector.get_active_id()
        if self.loading or panel_id is None:
            return
        length = round(self.dock_length.get_value())
        gap = round(self.dock_gap.get_value())
        reserve = self.dock_reserve.get_active()

        self.queue(("dock", panel_id), lambda: self.dock_manager.apply(panel_id, length, gap, reserve),
                   (length, gap, reserve), f"Panel {panel_id}: Dock-Einstellungen angewendet.", dock=True)

    def wait_for_dock(self, revision, success):
        self.cancel_dock_timer()
        self.show_status("Warte auf die Cinnamon-Erweiterung …")
        deadline = time.monotonic() + 8

        def check():
            try:
                status = self.dock_manager.status(revision)
                if status is not None:
                    errors = status["errors"]
                    if errors:
                        message = "Panel-Fehler: " + "; ".join(f"{key}: {value}" for key, value in errors.items())
                        self.show_error(f"{self.error_text}; {message}" if self.error_text else message)
                    else:
                        self.show_status(success)
                    self.dock_timer = None
                    self.maybe_finish_close()
                    return False
                if time.monotonic() >= deadline:
                    self.show_error(
                        "Keine Rückmeldung der Cinnamon-Erweiterung. Die gespeicherte Einstellung kann später aktiv werden."
                    )
                    self.dock_timer = None
                    self.maybe_finish_close()
                    return False
            except ERRORS as error:
                self.show_error(f"Fehler: {error}")
                self.dock_timer = None
                self.maybe_finish_close()
                return False
            return True

        self.dock_timer = GLib.timeout_add(200, check)

    def cancel_dock_timer(self):
        if self.dock_timer is not None:
            GLib.source_remove(self.dock_timer)
            self.dock_timer = None

    def cancel_all(self, *_args):
        for timer, _action, _value, _message, _dock in self.pending.values():
            if timer is not None:
                GLib.source_remove(timer)
        self.pending.clear()
        self.preview_pending = False
        self.dragging.clear()
        self.cancel_dock_timer()

    def on_close(self, *_args):
        if self.reset_requested:
            return True
        self.dragging.clear()
        if self.inflight is not None or self.pending or self.dock_timer is not None:
            self.closing = True
            self.root.set_sensitive(False)
            for key, (timer, action, value, message, dock) in self.pending.items():
                if timer is not None:
                    GLib.source_remove(timer)
                self.pending[key] = (None, action, value, message, dock)
            self.dispatch()
            return True
        self.finish_window()
        return False

    def maybe_finish_close(self):
        if not self.closing or self.inflight is not None or self.pending or self.dock_timer is not None:
            return
        if self.error_text is not None:
            self.closing = False
            self.root.set_sensitive(True)
            return
        self.finish_window()
        self.destroy()

    def reset_all(self, _button):
        if self.reset_requested:
            return
        self.cancel_all()
        self.error_text = None
        self.reset_error = None
        self.reset_requested = True
        self.root.set_sensitive(False)
        if self.inflight is not None:
            self.show_status("Warte auf die laufende Änderung …")
            return
        self.perform_reset()

    def perform_reset(self):
        self.cancel_dock_timer()
        self.inflight = ("reset", None)
        previous_error = self.reset_error
        self.reset_error = None

        def reset():
            return self.reset_backend(previous_error)

        future = self.executor.submit(reset)
        future.add_done_callback(lambda result: GLib.idle_add(self.reset_finished, result))

    def reset_backend(self, previous_error):
        errors = []
        if previous_error is not None:
            errors.append(f"Vorherige Änderung: {previous_error}")
        revision = None
        try:
            self.dock_manager.clear_preview()
        except ERRORS as error:
            errors.append(f"Live-Vorschau: {error}")
        try:
            revision = self.dock_manager.reset_all()
        except ERRORS as error:
            errors.append(f"Dock und Ecken: {error}")
        try:
            panel_ids = list(self.panel_manager.state())
            for panel_id in panel_ids:
                try:
                    self.panel_manager.reset(panel_id)
                except ERRORS as error:
                    errors.append(f"Panel {panel_id}: {error}")
        except ERRORS as error:
            errors.append(f"Panelgrößen: {error}")
        try:
            for panel_id in list(self.applet_manager.state()):
                try:
                    self.applet_manager.reset(panel_id)
                except ERRORS as error:
                    errors.append(f"Applets Panel {panel_id}: {error}")
        except ERRORS as error:
            errors.append(f"Applet-Anordnung: {error}")
        try:
            if self.manager.state() is not None:
                self.manager.reset()
        except ERRORS as error:
            errors.append(f"Theme: {error}")
        return revision, errors

    def reset_finished(self, future):
        self.inflight = None
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.reset_requested = False
        self.preview_active = False
        self.preview_values = {"panels": {}}
        try:
            revision, errors = future.result()
        except Exception as error:
            revision, errors = None, [str(error)]
        self.loading = True
        self.load_theme_controls()
        self.update_selected_panel()
        self.loading = False
        self.root.set_sensitive(True)
        message = "Nicht alles zurückgesetzt: " + "; ".join(errors) if errors else "Alle Änderungen zurückgesetzt."
        if errors:
            self.show_error(message)
        if revision is not None:
            self.wait_for_dock(revision, message)
        else:
            self.show_status(message)
        return GLib.SOURCE_REMOVE


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.cinnamon_customizer",
                         flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        try:
            window = self.props.active_window or Window(self)
            window.present()
        except (OSError, ValueError, RuntimeError, GLib.Error) as error:
            print(f"Start fehlgeschlagen: {error}", file=sys.stderr)
            self.quit()


def main():
    return Application().run(sys.argv)
