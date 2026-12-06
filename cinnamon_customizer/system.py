"""GSettings and Cinnamon D-Bus adapters."""

from gi.repository import Gio, GLib


class BackgroundSettings:
    def __init__(self):
        source = Gio.SettingsSchemaSource.get_default()
        background = source.lookup("org.cinnamon.desktop.background", True) if source else None
        slideshow = source.lookup("org.cinnamon.desktop.background.slideshow", True) if source else None
        if (background is None or slideshow is None
                or not all(background.has_key(key) for key in ("picture-uri", "picture-options", "picture-opacity"))
                or not slideshow.has_key("slideshow-enabled")):
            raise RuntimeError("Die Cinnamon-Hintergrundeinstellungen sind nicht verfügbar.")
        self.background = Gio.Settings.new("org.cinnamon.desktop.background")
        self.slideshow = Gio.Settings.new("org.cinnamon.desktop.background.slideshow")
        self.keys = {
            "uri": (self.background, "picture-uri"),
            "options": (self.background, "picture-options"),
            "opacity": (self.background, "picture-opacity"),
            "slideshow": (self.slideshow, "slideshow-enabled"),
        }

    def picture_uri(self):
        return self.value("uri")

    def picture_options(self):
        return self.value("options")

    def picture_opacity(self):
        return self.value("opacity")

    def slideshow_enabled(self):
        return self.value("slideshow")

    def value(self, key):
        settings, name = self.keys[key]
        if key == "slideshow":
            return settings.get_boolean(name)
        if key == "opacity":
            return settings.get_int(name)
        return settings.get_string(name)

    def check_writable(self, key):
        settings, name = self.keys[key]
        if not settings.is_writable(name):
            raise RuntimeError(f"Die Cinnamon-Einstellung {name} ist nicht schreibbar.")

    def set_value(self, key, value):
        settings, name = self.keys[key]
        self.check_writable(key)
        if key == "slideshow":
            saved = settings.set_boolean(name, value)
        elif key == "opacity":
            saved = settings.set_int(name, value)
        else:
            saved = settings.set_string(name, value)
        Gio.Settings.sync()
        if not saved or self.value(key) != value:
            raise RuntimeError(f"Die Cinnamon-Einstellung {name} konnte nicht gespeichert werden.")


class CinnamonSettings:
    def __init__(self):
        source = Gio.SettingsSchemaSource.get_default()
        if source is None or source.lookup("org.cinnamon.theme", True) is None:
            raise RuntimeError("Das GSettings-Schema org.cinnamon.theme ist nicht installiert.")
        panel_schema = source.lookup("org.cinnamon", True)
        if panel_schema is None or not all(panel_schema.has_key(key) for key in (
                "panels-enabled", "panels-height", "panels-autohide", "enabled-extensions")):
            raise RuntimeError("Die Cinnamon-Panel-Einstellungen sind nicht verfügbar.")
        self.settings = Gio.Settings.new("org.cinnamon.theme")
        self.panel_settings = Gio.Settings.new("org.cinnamon")

    def get_theme(self):
        return self.settings.get_string("name")

    def set_theme(self, name):
        if not self.settings.is_writable("name"):
            raise RuntimeError("Die Cinnamon-Theme-Einstellung ist nicht schreibbar.")
        if not self.settings.set_string("name", name):
            raise RuntimeError("Das Cinnamon-Theme konnte nicht gesetzt werden.")
        Gio.Settings.sync()

    def get_panels(self):
        return self.panel_settings.get_strv("panels-enabled")

    def get_panel_sizes(self):
        return self.panel_settings.get_strv("panels-height")

    def get_panels_autohide(self):
        return self.panel_settings.get_strv("panels-autohide")

    def set_panel_sizes(self, sizes):
        if not self.panel_settings.is_writable("panels-height"):
            raise RuntimeError("Die Cinnamon-Panelgröße ist nicht schreibbar.")
        if not self.panel_settings.set_strv("panels-height", sizes):
            raise RuntimeError("Die Cinnamon-Panelgröße konnte nicht gesetzt werden.")
        Gio.Settings.sync()
        if self.panel_settings.get_strv("panels-height") != sizes:
            raise RuntimeError("Die Cinnamon-Panelgröße wurde nicht gespeichert.")

    def get_enabled_applets(self):
        return self.panel_settings.get_strv("enabled-applets")

    def set_enabled_applets(self, applets):
        if not self.panel_settings.is_writable("enabled-applets"):
            raise RuntimeError("Die Cinnamon-Applets sind nicht schreibbar.")
        if not self.panel_settings.set_strv("enabled-applets", applets):
            raise RuntimeError("Die Applet-Anordnung konnte nicht gesetzt werden.")
        Gio.Settings.sync()
        if self.panel_settings.get_strv("enabled-applets") != applets:
            raise RuntimeError("Die Applet-Anordnung wurde nicht gespeichert.")

    def allocate_applet_id(self):
        key = "next-applet-id"
        if not self.panel_settings.is_writable(key):
            raise RuntimeError("Die nächste Applet-ID ist nicht schreibbar.")
        next_id = self.panel_settings.get_int(key)
        used = {entry.split(":")[4] for entry in self.get_enabled_applets() if len(entry.split(":")) >= 5}
        while str(next_id) in used:
            next_id += 1
        if not self.panel_settings.set_int(key, next_id + 1):
            raise RuntimeError("Die nächste Applet-ID konnte nicht gespeichert werden.")
        Gio.Settings.sync()
        return str(next_id)

    def wait_for_menu(self, uuid, instance_id, old_uuid, old_id):
        import time
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        code = ("(() => { let m = imports.ui.main.AppletManager; "
                f"return !!m.get_object_for_uuid('{uuid}', '{instance_id}') && "
                f"!m.get_object_for_uuid('{old_uuid}', '{old_id}'); }})()")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = connection.call_sync(
                "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "Eval",
                GLib.Variant("(s)", (code,)), GLib.VariantType.new("(bs)"),
                Gio.DBusCallFlags.NO_AUTO_START, 2000, None,
            )
            success, value = result.unpack()
            if not success:
                raise RuntimeError("Cinnamon erlaubt die Prüfung des Menüwechsels nicht.")
            if value == "true":
                return
            time.sleep(0.1)
        raise RuntimeError("Cinnamon hat den Menüwechsel nicht rechtzeitig abgeschlossen.")

    def get_enabled_extensions(self):
        return self.panel_settings.get_strv("enabled-extensions")

    def set_enabled_extensions(self, extensions):
        if not self.panel_settings.is_writable("enabled-extensions"):
            raise RuntimeError("Die Cinnamon-Erweiterungen sind nicht schreibbar.")
        if not self.panel_settings.set_strv("enabled-extensions", extensions):
            raise RuntimeError("Die Dock-Erweiterung konnte nicht aktiviert werden.")
        Gio.Settings.sync()
        if self.panel_settings.get_strv("enabled-extensions") != extensions:
            raise RuntimeError("Die aktivierten Erweiterungen wurden nicht gespeichert.")

    def cinnamon_version(self):
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        result = connection.call_sync(
            "org.Cinnamon", "/org/Cinnamon", "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", ("org.Cinnamon", "CinnamonVersion")),
            GLib.VariantType.new("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 5000, None,
        )
        return result.unpack()[0]

    def reload_extension(self, extension_id):
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        connection.call_sync(
            "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ReloadXlet",
            GLib.Variant("(ss)", (extension_id, "EXTENSION")), GLib.VariantType.new("()"),
            Gio.DBusCallFlags.NO_AUTO_START, 5000, None,
        )


def reload_theme():
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    connection.call_sync(
        "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ReloadTheme",
        None, GLib.VariantType.new("()"), Gio.DBusCallFlags.NO_AUTO_START,
        5000, None,
    )
