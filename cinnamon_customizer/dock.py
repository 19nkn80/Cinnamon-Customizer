"""Installation and persistent per-panel configuration of the dock extension."""

import json
import hashlib
from pathlib import Path
import re
import shutil
import time
import uuid

from gi.repository import Gio, GLib

from .backend import atomic_write


EXTENSION_ID = "panel-dock@cinnamon-customizer.local"
EXTENSION_SOURCE = Path(__file__).parent / "extension"
PREVIOUS_EXTENSION_HASH = "2503376f818290daf8b5a3dc30453b9399acff3812a64d0d7a83dc81ab3acad0"
PREVIOUS_MENU_EXTENSION_HASH = "b428d4025ee4e537304620365950572b8984b53b95997a8420a15279a3855031"
PREVIOUS_CLASSIC_VIEW_EXTENSION_HASH = "48747d371c40e06f82fd304418a23b31121c436856c29c091c2e7643a0673055"
PREVIOUS_CLASSIC_LAYOUT_EXTENSION_HASH = "0a2e88f6774f8379c0193ff9545e9bc7fa70daab5e69f58b015ebdeb2139b3e4"
PREVIOUS_CLASSIC_CATEGORIES_EXTENSION_HASH = "345137a71c72868a98ba930359a203797139a4e7d9f53d28e147f668371f0f11"
PREVIOUS_CLASSIC_RESIZE_EXTENSION_HASH = "ca6ab825eeb52f41752d069da700f58e70a8ffd620f7df372f8ebf986312d123"
PREVIOUS_CLASSIC_SCROLL_EXTENSION_HASH = "b8336b31676ed02d9a170262886f9e0ec11b5a86c09dc1cf3197662de9a86557"
PREVIOUS_CLASSIC_COLUMNS_EXTENSION_HASH = "ba786feac3bb6f7f998f5c4c7ef4bae9e639423b79558de6bc014da4e461491d"
PREVIOUS_CLASSIC_ALIGNMENT_EXTENSION_HASH = "ff28e1adfc68c2f9683643f3b83b4336e85dd7a672f3bca3e4c75a0753755e94"
PREVIOUS_BUTTON_GAP_EXTENSION_HASH = "eda873e5b4548b5783b4c13460f5092be8c316848789c268a4d8623867f534a1"
PREVIOUS_RADIUS_EXTENSION_HASH = "658508332cc2093e90a3d5d4aa79b89d57d38689fadbc8dbfa4b45a5a364f889"
PREVIOUS_PADDING_EXTENSION_HASH = "ef9cab79f4ad2616c424737cc7876c30fe72f6e101615764cca4ae0d0a4823c0"
PREVIOUS_GTK_EXTENSION_HASH = "643bcedec1218e0b2ba14ac82632e1ddd26523680c6deaeae42df77fd2aa5e75"
PREVIOUS_DIRECT_PREVIEW_EXTENSION_HASH = "7b442146cd38f9ff7b56afbdb08ce27e583f4a5e6019121d6a7e2a2aa76158a9"
PREVIOUS_ANIMATED_PREVIEW_EXTENSION_HASH = "b5d3d72896acb91ced4e517cba5ff4d492a7edfb5e0f8f45b36d08ac26e2bcef"
PREVIOUS_GEOMETRY_FIX_EXTENSION_HASH = "3c5ab7b8c9ad1f15adda77f5e36cd6762dc16e65e936d08d731cffc9f6ffff72"
PREVIOUS_SYSTEM_GAP_EXTENSION_HASH = "0bebf6a13e8a336d3dbe9087e4796ad6768c5e71bd81595f28e073836cafd745"
PREVIOUS_GROUPS_EXTENSION_HASH = "0b81e988909378b03dc7ec2c6450a25fbc9e2dd76c18016fe4b0d571013b68a4"
PREVIOUS_ZONES_EXTENSION_HASH = "4d18cd71397dd8cf021664d1b21eeed414e66ab0ec9dba04d4c4b29f7466642b"
ZONE_LIMITS = {"inset": (0, 200), "spacing": (0, 40)}
PREVIEW_PATH = "/org/Cinnamon/Customizer"
PREVIEW_INTERFACE = "io.github.CinnamonCustomizer"


class DockManager:
    def __init__(self, settings, panel_manager, data_home, state_dir, backup):
        self.settings = settings
        self.panel_manager = panel_manager
        self.extension_dir = Path(data_home) / "cinnamon" / "extensions" / EXTENSION_ID
        self.state_dir = Path(state_dir)
        self.config_file = self.state_dir / "dock-layout.json"
        self.status_file = self.state_dir / "dock-status.json"
        self.backup = backup
        self.preview_connection = None

    def config(self):
        if not self.config_file.exists():
            return {"revision": "", "panels": {}}
        with self.config_file.open(encoding="utf-8") as file:
            config = json.load(file)
        if (not isinstance(config, dict) or set(config) != {"revision", "panels"}
                or not isinstance(config["revision"], str) or not isinstance(config["panels"], dict)):
            raise ValueError("Die Dock-Konfiguration ist beschädigt.")
        for panel_id, value in config["panels"].items():
            if not isinstance(panel_id, str) or not re.fullmatch(r"[0-9]+", panel_id):
                raise ValueError("Die Dock-Konfiguration enthält eine ungültige Panel-ID.")
            self.validate(value)
        return config

    @staticmethod
    def validate(value):
        if (not isinstance(value, dict) or not value
                or set(value) - {"length", "gap", "reserve", "radius", "zones", "groups"}):
            raise ValueError("Ungültige Dock-Konfiguration.")
        geometry = {"length", "gap", "reserve"} & set(value)
        if geometry:
            if geometry != {"length", "gap", "reserve"}:
                raise ValueError("Unvollständige Dock-Abmessungen.")
            if type(value["length"]) is not int or not 25 <= value["length"] <= 100:
                raise ValueError("Die Dock-Länge muss zwischen 25 und 100 Prozent liegen.")
            if type(value["gap"]) is not int or not 0 <= value["gap"] <= 100:
                raise ValueError("Der Randabstand muss zwischen 0 und 100 liegen.")
            if not isinstance(value["reserve"], bool):
                raise ValueError("Ungültige Einstellung für den Fensterbereich.")
        if "radius" in value and (type(value["radius"]) is not int or not 0 <= value["radius"] <= 50):
            raise ValueError("Die Eckenrundung muss zwischen 0 und 50 liegen.")
        if "zones" in value:
            zones = value["zones"]
            if (not isinstance(zones, dict) or not zones or set(zones) - {"left", "center", "right"}
                    or not all(isinstance(item, dict) and item and set(item) <= set(ZONE_LIMITS)
                               and all(type(number) is int and ZONE_LIMITS[key][0] <= number <= ZONE_LIMITS[key][1]
                                       for key, number in item.items())
                               for zone, item in zones.items())):
                raise ValueError("Ungültige Zonen-Abstände.")
        if "groups" in value:
            groups = value["groups"]
            if (not isinstance(groups, dict) or not groups or set(groups) - {"menu", "apps", "system", "buttons"}
                    or not all(type(number) is int and 0 <= number <= 200 for number in groups.values())):
                raise ValueError("Ungültige Gruppen-Abstände.")

    def install(self):
        if self.extension_dir.is_symlink():
            raise RuntimeError("Das Erweiterungsverzeichnis ist ein symbolischer Link.")
        if self.extension_dir.exists():
            if {path.name for path in self.extension_dir.iterdir()} != {"metadata.json", "extension.js"}:
                raise RuntimeError("Das Erweiterungsverzeichnis enthält unerwartete Dateien.")
            for name in ("metadata.json", "extension.js"):
                target = self.extension_dir / name
                if target.is_symlink() or not target.is_file():
                    raise RuntimeError("Die installierte Dock-Erweiterung unterscheidet sich; sie wird nicht überschrieben.")
            metadata = (self.extension_dir / "metadata.json").read_bytes()
            old_script = (self.extension_dir / "extension.js").read_bytes()
            new_script = (EXTENSION_SOURCE / "extension.js").read_bytes()
            if metadata != (EXTENSION_SOURCE / "metadata.json").read_bytes():
                raise RuntimeError("Die installierte Dock-Erweiterung unterscheidet sich; sie wird nicht überschrieben.")
            if old_script == new_script:
                return None
            if hashlib.sha256(old_script).hexdigest() not in {
                    PREVIOUS_EXTENSION_HASH, PREVIOUS_RADIUS_EXTENSION_HASH, PREVIOUS_PADDING_EXTENSION_HASH,
                    PREVIOUS_GTK_EXTENSION_HASH, PREVIOUS_DIRECT_PREVIEW_EXTENSION_HASH,
                    PREVIOUS_ANIMATED_PREVIEW_EXTENSION_HASH, PREVIOUS_GEOMETRY_FIX_EXTENSION_HASH,
                    PREVIOUS_ZONES_EXTENSION_HASH,
                    PREVIOUS_GROUPS_EXTENSION_HASH,
                    PREVIOUS_SYSTEM_GAP_EXTENSION_HASH, PREVIOUS_BUTTON_GAP_EXTENSION_HASH,
                    PREVIOUS_MENU_EXTENSION_HASH, PREVIOUS_CLASSIC_VIEW_EXTENSION_HASH,
                    PREVIOUS_CLASSIC_LAYOUT_EXTENSION_HASH, PREVIOUS_CLASSIC_CATEGORIES_EXTENSION_HASH,
                    PREVIOUS_CLASSIC_RESIZE_EXTENSION_HASH, PREVIOUS_CLASSIC_SCROLL_EXTENSION_HASH,
                    PREVIOUS_CLASSIC_COLUMNS_EXTENSION_HASH, PREVIOUS_CLASSIC_ALIGNMENT_EXTENSION_HASH}:
                raise RuntimeError("Die installierte Dock-Erweiterung unterscheidet sich; sie wird nicht überschrieben.")
            atomic_write(self.extension_dir / "extension.js", new_script.decode("utf-8"))
            return old_script.decode("utf-8")
        self.extension_dir.parent.mkdir(parents=True, exist_ok=True)
        self.extension_dir.mkdir()
        created = []
        try:
            for name in ("metadata.json", "extension.js"):
                target = self.extension_dir / name
                with target.open("xb") as file:
                    created.append(target)
                    with (EXTENSION_SOURCE / name).open("rb") as source:
                        shutil.copyfileobj(source, file)
        except Exception:
            for path in created:
                path.unlink()
            self.extension_dir.rmdir()
            raise
        return None

    def prepare_preview(self):
        if self.preview_connection is not None:
            return
        version = self.settings.cinnamon_version()
        if not re.match(r"^6\.6(?:\.|$)", version):
            raise RuntimeError(f"Die Live-Vorschau unterstützt derzeit nur Cinnamon 6.6 (aktuell: {version}).")
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        old_script = self.install()
        try:
            enabled = self.settings.get_enabled_extensions()
            if EXTENSION_ID not in enabled:
                self.backup()
                self.settings.set_enabled_extensions(enabled + [EXTENSION_ID])
            elif old_script is not None:
                self.settings.reload_extension(EXTENSION_ID)
        except Exception as error:
            if old_script is not None:
                try:
                    atomic_write(self.extension_dir / "extension.js", old_script)
                except OSError as rollback_error:
                    raise RuntimeError(f"Vorschau-Aktivierung fehlgeschlagen: {error}; "
                                       f"Rücknahme fehlgeschlagen: {rollback_error}") from error
            raise
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        deadline = time.monotonic() + 8
        while True:
            try:
                result = connection.call_sync(
                    "org.Cinnamon", PREVIEW_PATH, "org.freedesktop.DBus.Introspectable", "Introspect",
                    None, GLib.VariantType.new("(s)"), Gio.DBusCallFlags.NO_AUTO_START, 1000, None,
                )
                if PREVIEW_INTERFACE not in result.unpack()[0]:
                    raise RuntimeError("Die Cinnamon-Erweiterung stellt die Live-Vorschau noch nicht bereit.")
                break
            except (GLib.Error, RuntimeError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.05)
        self.preview_connection = connection

    def preview(self, values):
        self.prepare_preview()
        result = self.preview_connection.call_sync(
            "org.Cinnamon", PREVIEW_PATH, PREVIEW_INTERFACE, "Preview",
            GLib.Variant("(s)", (json.dumps(values),)), GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NO_AUTO_START, 2000, None,
        )
        errors = json.loads(result.unpack()[0])
        if errors:
            raise RuntimeError("Panel-Vorschau: " + "; ".join(f"{key}: {value}" for key, value in errors.items()))

    def clear_preview(self):
        if self.preview_connection is None:
            return
        self.preview_connection.call_sync(
            "org.Cinnamon", PREVIEW_PATH, PREVIEW_INTERFACE, "ClearPreview",
            None, GLib.VariantType.new("()"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None,
        )

    def set_menu_mode(self, panel_id, enabled):
        self.prepare_preview()
        result = self.preview_connection.call_sync(
            "org.Cinnamon", PREVIEW_PATH, PREVIEW_INTERFACE, "SetMenuMode",
            GLib.Variant("(sb)", (panel_id, enabled)), GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NO_AUTO_START, 5000, None,
        )
        error = result.unpack()[0]
        if error:
            raise RuntimeError(f"Menü konnte nicht aktiviert werden: {error}")

    def set_menu_size(self, panel_id, width, height):
        self.prepare_preview()
        result = self.preview_connection.call_sync(
            "org.Cinnamon", PREVIEW_PATH, PREVIEW_INTERFACE, "SetMenuSize",
            GLib.Variant("(sii)", (panel_id, width, height)), GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NO_AUTO_START, 5000, None,
        )
        error = result.unpack()[0]
        if error:
            raise RuntimeError(f"Menügröße konnte nicht gesetzt werden: {error}")

    def apply(self, panel_id, length, gap, reserve):
        return self.update(panel_id, {"length": length, "gap": gap, "reserve": reserve})

    def apply_radius(self, panel_id, radius):
        return self.update(panel_id, {"radius": radius})

    def apply_zones(self, panel_id, zones):
        return self.update(panel_id, {"zones": zones})

    def apply_groups(self, panel_id, groups):
        return self.update(panel_id, {"groups": groups})

    def update(self, panel_id, changes):
        previous = self.config()
        value = dict(previous["panels"].get(panel_id, {}))
        value.update(changes)
        self.validate(value)
        if panel_id not in {item[0] for item in self.panel_manager.panels()}:
            raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
        autohide = [entry for entry in self.settings.get_panels_autohide()
                    if entry.split(":", 1)[0] == panel_id]
        if len(autohide) > 1 or (autohide and autohide[0] not in (
                f"{panel_id}:false", f"{panel_id}:true", f"{panel_id}:intel")):
            raise ValueError("Die automatische Panel-Ausblendung ist ungültig konfiguriert.")
        if "length" in value and autohide and autohide[0] != f"{panel_id}:false":
            raise RuntimeError("Bitte zuerst das automatische Ausblenden dieses Panels deaktivieren.")
        version = self.settings.cinnamon_version()
        if not re.match(r"^6\.6(?:\.|$)", version):
            raise RuntimeError(f"Die Dock-Erweiterung unterstützt derzeit nur Cinnamon 6.6 (aktuell: {version}).")
        self.backup()
        old_script = self.install()
        config = {"revision": uuid.uuid4().hex, "panels": dict(previous["panels"])}
        config["panels"][panel_id] = value
        try:
            atomic_write(self.config_file, json.dumps(config))
            enabled = self.settings.get_enabled_extensions()
            if EXTENSION_ID not in enabled:
                self.settings.set_enabled_extensions(enabled + [EXTENSION_ID])
            elif old_script is not None:
                self.settings.reload_extension(EXTENSION_ID)
        except Exception as error:
            try:
                atomic_write(self.config_file, json.dumps(previous))
                if old_script is not None:
                    atomic_write(self.extension_dir / "extension.js", old_script)
            except OSError as rollback_error:
                raise RuntimeError(f"Aktivierung fehlgeschlagen: {error}; Rücknahme fehlgeschlagen: {rollback_error}") from error
            raise
        return config["revision"]

    def reset_all(self):
        config = self.config()
        if not config["panels"]:
            return None
        self.backup()
        config["panels"] = {}
        config["revision"] = uuid.uuid4().hex
        atomic_write(self.config_file, json.dumps(config))
        return config["revision"]

    def reset(self, panel_id):
        config = self.config()
        if panel_id not in config["panels"]:
            raise RuntimeError("Für dieses Panel ist kein Dock eingestellt.")
        self.backup()
        del config["panels"][panel_id]
        config["revision"] = uuid.uuid4().hex
        atomic_write(self.config_file, json.dumps(config))
        return config["revision"]

    def status(self, revision):
        if not self.status_file.exists():
            return None
        with self.status_file.open(encoding="utf-8") as file:
            status = json.load(file)
        if (not isinstance(status, dict) or not isinstance(status.get("revision"), str)
                or not isinstance(status.get("errors"), dict)):
            raise ValueError("Die Rückmeldung der Dock-Erweiterung ist beschädigt.")
        return status if status["revision"] == revision else None
