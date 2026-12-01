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
from .panels import PanelSizeManager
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
        self.manager = PreviewManager(self.settings, reload_theme, home, data_home, data_dirs, state_home)
        self.panel_manager = PanelSizeManager(self.settings, self.manager.state_dir, self.manager.backup)
        self.dock_manager = DockManager(self.settings, self.panel_manager, data_home,
                                        self.manager.state_dir, self.manager.backup)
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
        for scale in (self.opacity, self.panel_size, self.radius, self.dock_length, self.dock_gap):
            controllers = scale.observe_controllers()
            for index in range(controllers.get_n_items()):
                controller = controllers.get_item(index)
                if isinstance(controller, Gtk.GestureDrag):
                    controller.connect("drag-begin", self.slider_begin, scale)
                    controller.connect("drag-end", self.slider_end, scale)
                    controller.connect("cancel", self.slider_cancel, scale)
        self.dock_reserve = Gtk.CheckButton(label="Platz für maximierte Fenster freihalten")
        self.dock_reserve.connect("toggled", self.schedule_dock)
        panel_box.append(self.dock_reserve)

        reset = Gtk.Button(label="Panel- und Dock-Änderungen zurücksetzen")
        reset.connect("clicked", self.reset_all)
        box.append(reset)

        background_scroll = Gtk.ScrolledWindow()
        background_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.notebook.append_page(background_scroll, Gtk.Label(label="Desktop Hintergrund"))
        background_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                 margin_start=20, margin_end=20, margin_top=20, margin_bottom=20)
        background_scroll.set_child(background_box)
        background_box.append(Gtk.Label(label="Aktueller Hintergrund", xalign=0))
        self.background_current = Gtk.Label(xalign=0, wrap=True)
        background_box.append(self.background_current)
        self.background_preview = Gtk.Image()
        self.background_preview.set_halign(Gtk.Align.START)
        background_box.append(self.background_preview)
        background_box.append(Gtk.Label(
            label="Eigene Bilder (Kopien; Originaldateien bleiben erhalten)", xalign=0, wrap=True
        ))
        self.background_list = Gtk.ListBox()
        self.background_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.background_list.connect("row-selected", self.update_background_buttons)
        self.background_list.connect("row-activated", self.apply_background)
        background_buttons = Gtk.Box(spacing=8)
        background_box.append(background_buttons)
        self.background_add = Gtk.Button(label="Bild hinzufügen")
        self.background_add.connect("clicked", self.add_background)
        background_buttons.append(self.background_add)
        self.background_apply = Gtk.Button(label="Als Hintergrund verwenden")
        self.background_apply.connect("clicked", self.apply_background)
        background_buttons.append(self.background_apply)
        self.background_remove = Gtk.Button(label="Entfernen")
        self.background_remove.connect("clicked", self.remove_background)
        background_buttons.append(self.background_remove)
        background_box.append(self.background_list)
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
            self.background_apply.set_sensitive(False)
            self.background_remove.set_sensitive(False)
            self.background_current.set_text("Hintergrundverwaltung nicht verfügbar.")
            self.show_error(f"Fehler: {error}")
        self.settings_signal_ids = []
        for settings, key, callback in (
                (self.settings.settings, "name", self.update_theme),
                (self.settings.panel_settings, "panels-enabled", self.update_panels),
                (self.settings.panel_settings, "panels-height", self.update_current_size)):
            handler = settings.connect(f"changed::{key}", self.settings_changed, callback)
            self.settings_signal_ids.append((settings, handler))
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

    def add_background(self, *_args):
        dialog = Gtk.FileChooserNative(
            title="Bild hinzufügen", transient_for=self, action=Gtk.FileChooserAction.OPEN,
            accept_label="Hinzufügen", cancel_label="Abbrechen",
        )
        image_filter = Gtk.FileFilter()
        image_filter.set_name("Bilder")
        image_filter.add_pixbuf_formats()
        dialog.add_filter(image_filter)
        def response(dialog, response_id):
            try:
                if response_id != Gtk.ResponseType.ACCEPT:
                    return
                file = dialog.get_file()
                path = file.get_path() if file is not None else None
                if path is None:
                    raise ValueError("Bitte eine lokale Bilddatei auswählen.")
                self.error_text = None
                added = self.background_manager.add(path)
                self.refresh_backgrounds(added)
                self.show_status("Bildkopie hinzugefügt.")
            except ERRORS as error:
                self.show_error(f"Fehler: {error}")
            finally:
                dialog.destroy()

        dialog.connect("response", response)
        dialog.show()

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
        try:
            panels = self.panel_manager.panels()
            positions = {"top": "oben", "bottom": "unten", "left": "links", "right": "rechts"}
            for panel_id, monitor, position in panels:
                self.panel_selector.append(panel_id, f"Panel {panel_id} – Monitor {monitor}, {positions[position]}")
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
            enabled = panel_id is not None
            for widget in (self.panel_size, self.radius, self.dock_length, self.dock_gap, self.dock_reserve):
                widget.set_sensitive(enabled)
            if not enabled:
                self.panel_size_label.set_text("Kein Panel ausgewählt.")
                return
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
        except ERRORS as error:
            self.show_error(f"Fehler: {error}")
            for widget in (self.panel_size, self.radius, self.dock_length, self.dock_gap, self.dock_reserve):
                widget.set_sensitive(False)
        finally:
            self.loading = previous_loading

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
