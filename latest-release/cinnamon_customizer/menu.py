"""Switch the built-in menu presentation and migrate the former applet safely."""

import json
from pathlib import Path
import re

from gi.repository import GLib

from .backend import atomic_write
from .panels import parse_panels


STANDARD_MENU = "menu@cinnamon.org"
CLASSIC_MENU = "classic-menu@fredcw"
MENU_UUIDS = (STANDARD_MENU, CLASSIC_MENU)
DEFAULT_MENU_SIZE = (614, 539)
MENU_WIDTH = (440, 1200)
MENU_HEIGHT = (300, 1000)
ENTRY = re.compile(r"(panel[0-9]+):(left|center|right):([0-9]+):([^:]+):([0-9]+)(:.*)?")


def menu_entry(entries, panel_id):
    matches = []
    for index, entry in enumerate(entries):
        match = ENTRY.fullmatch(entry)
        if match and match[1] == f"panel{panel_id}" and match[4] in MENU_UUIDS:
            matches.append((index, match))
    if len(matches) > 1:
        raise RuntimeError("Dieses Panel enthält mehrere unterstützte Menüs. Bitte nur eines verwenden.")
    if not matches:
        raise RuntimeError("Dieses Panel enthält kein unterstütztes Menü-Applet.")
    return matches[0]


class MenuManager:
    def __init__(self, settings, state_dir, backup, home, config_home, dock):
        self.settings = settings
        self.state_file = Path(state_dir) / "menu-configurations.json"
        self.backup = backup
        self.config_roots = (Path(config_home) / "cinnamon" / "spices",
                             Path(home) / ".cinnamon" / "configs")
        self.mode_file = Path(state_dir) / "menu-modes.json"
        self.size_file = Path(state_dir) / "menu-sizes.json"
        self.dock = dock

    def size(self, panel_id):
        if not self.size_file.exists():
            return DEFAULT_MENU_SIZE
        data = json.loads(self.size_file.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or set(data) != {"panels"} or not isinstance(data["panels"], dict)):
            raise ValueError("Die gespeicherten Menügrößen sind beschädigt.")
        for key, value in data["panels"].items():
            if (not isinstance(key, str) or not re.fullmatch(r"[0-9]+", key)
                    or not isinstance(value, dict) or set(value) != {"width", "height"}
                    or type(value["width"]) is not int or not MENU_WIDTH[0] <= value["width"] <= MENU_WIDTH[1]
                    or type(value["height"]) is not int or not MENU_HEIGHT[0] <= value["height"] <= MENU_HEIGHT[1]):
                raise ValueError("Die gespeicherten Menügrößen sind beschädigt.")
        value = data["panels"].get(panel_id)
        return (value["width"], value["height"]) if value else DEFAULT_MENU_SIZE

    def set_size(self, panel_id, width, height):
        if (panel_id not in {panel[0] for panel in parse_panels(self.settings.get_panels())}
                or type(width) is not int or not MENU_WIDTH[0] <= width <= MENU_WIDTH[1]
                or type(height) is not int or not MENU_HEIGHT[0] <= height <= MENU_HEIGHT[1]):
            raise ValueError("Ungültige Menügröße oder Panel-ID.")
        self.dock.set_menu_size(panel_id, width, height)

    def state(self):
        if not self.state_file.exists():
            return {}
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Die gespeicherten Menü-Konfigurationen sind beschädigt.")
        for panel, record in state.items():
            if (not isinstance(panel, str) or not re.fullmatch(r"[0-9]+", panel)
                    or not isinstance(record, dict) or set(record) != {"last", "pending", "configs"}
                    or not isinstance(record["last"], str) or not ENTRY.fullmatch(record["last"])
                    or (record["pending"] is not None
                        and (not isinstance(record["pending"], str) or not ENTRY.fullmatch(record["pending"])))
                    or not isinstance(record["configs"], dict) or set(record["configs"]) - set(MENU_UUIDS)):
                raise ValueError("Die gespeicherten Menü-Konfigurationen sind beschädigt.")
            for snapshots in record["configs"].values():
                if (not isinstance(snapshots, list) or len(snapshots) != 2
                        or not all(item is None or isinstance(item, str) for item in snapshots)):
                    raise ValueError("Die gespeicherten Menü-Konfigurationen sind beschädigt.")
        return state

    def current(self, panel_id):
        uuid = menu_entry(self.settings.get_enabled_applets(), panel_id)[1][4]
        if uuid == CLASSIC_MENU:
            return CLASSIC_MENU
        return CLASSIC_MENU if self.modes()["panels"].get(panel_id, False) else STANDARD_MENU

    def modes(self):
        if not self.mode_file.exists():
            return {"panels": {}}
        modes = json.loads(self.mode_file.read_text(encoding="utf-8"))
        if (not isinstance(modes, dict) or set(modes) != {"panels"} or not isinstance(modes["panels"], dict)
                or not all(isinstance(key, str) and re.fullmatch(r"[0-9]+", key) and type(value) is bool
                           for key, value in modes["panels"].items())):
            raise ValueError("Die Menü-Konfiguration ist beschädigt.")
        return modes

    def switch(self, panel_id, target):
        if target not in MENU_UUIDS:
            raise ValueError("Unbekannte Menü-Variante.")
        if panel_id not in {panel[0] for panel in parse_panels(self.settings.get_panels())}:
            raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
        entries = self.settings.get_enabled_applets()
        source = menu_entry(entries, panel_id)[1][4]
        previous = self.modes()
        enabled = target == CLASSIC_MENU
        if source == STANDARD_MENU and previous["panels"].get(panel_id, False) == enabled:
            return
        self.dock.prepare_preview()
        migrated = False
        try:
            if source == CLASSIC_MENU:
                self.replace_legacy(panel_id, STANDARD_MENU)
                migrated = True
            self.backup()
            updated = {"panels": dict(previous["panels"])}
            updated["panels"][panel_id] = enabled
            atomic_write(self.mode_file, json.dumps(updated))
            self.dock.set_menu_mode(panel_id, enabled)
        except (OSError, ValueError, RuntimeError, GLib.Error) as error:
            rollback_errors = []
            try:
                atomic_write(self.mode_file, json.dumps(previous))
                self.dock.set_menu_mode(panel_id, previous["panels"].get(panel_id, False))
            except (OSError, ValueError, RuntimeError, GLib.Error) as rollback_error:
                rollback_errors.append(str(rollback_error))
            if migrated:
                try:
                    self.replace_legacy(panel_id, CLASSIC_MENU)
                except (OSError, ValueError, RuntimeError, GLib.Error) as rollback_error:
                    rollback_errors.append(str(rollback_error))
            detail = f"; Rücknahme fehlgeschlagen: {'; '.join(rollback_errors)}" if rollback_errors else ""
            raise RuntimeError(f"Menüwechsel fehlgeschlagen: {error}{detail}") from error

    def paths(self, uuid, instance_id):
        return [root / uuid / f"{instance_id}.json" for root in self.config_roots]

    def replace_legacy(self, panel_id, target):
        if target not in MENU_UUIDS:
            raise ValueError("Unbekannte Menü-Variante.")
        if panel_id not in {panel[0] for panel in parse_panels(self.settings.get_panels())}:
            raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
        entries = self.settings.get_enabled_applets()
        index, match = menu_entry(entries, panel_id)
        source, old_id = match[4], match[5]
        if source == target:
            return
        state = self.state()
        record = state.get(panel_id)
        if record:
            identities = {(ENTRY.fullmatch(entry)[4], ENTRY.fullmatch(entry)[5])
                          for entry in (record["last"], record["pending"]) if entry is not None}
            if (source, old_id) not in identities:
                raise RuntimeError("Das Menü wurde extern geändert; gespeicherte Einstellungen werden nicht überschrieben.")
            record["last"] = entries[index]
            record["pending"] = None
        self.settings.wait_for_menu(source, old_id, target, old_id)
        self.backup()
        snapshots = []
        for path in self.paths(source, old_id):
            if path.is_symlink():
                raise RuntimeError("Eine Menü-Konfiguration ist ein symbolischer Link.")
            snapshots.append(path.read_text(encoding="utf-8") if path.exists() else None)
        new_id = self.settings.allocate_applet_id()
        new_entry = f"{match[1]}:{match[2]}:{match[3]}:{target}:{new_id}{match[6] or ''}"
        if record is None:
            record = {"last": entries[index], "pending": None, "configs": {}}
            state[panel_id] = record
        record["configs"][source] = snapshots
        record["pending"] = new_entry
        atomic_write(self.state_file, json.dumps(state))
        target_paths = self.paths(target, new_id)
        for path, content in zip(target_paths, record["configs"].get(target, [None, None])):
            if path.exists() or path.is_symlink():
                raise RuntimeError("Die neue Menü-ID besitzt bereits eine Konfiguration.")
            if content is not None:
                atomic_write(path, content)
        if self.settings.get_enabled_applets() != entries:
            raise RuntimeError("Die Applet-Anordnung wurde während des Menüwechsels geändert.")
        updated = list(entries)
        updated[index] = new_entry
        self.settings.set_enabled_applets(updated)
        record["last"] = new_entry
        record["pending"] = None
        atomic_write(self.state_file, json.dumps(state))
        try:
            self.settings.wait_for_menu(target, new_id, source, old_id)
        except (RuntimeError, GLib.Error) as error:
            if self.settings.get_enabled_applets() != updated:
                raise RuntimeError(f"{error} Die Applets wurden extern geändert; Menü-Einstellungen sind gesichert.") from error
            target_snapshots = []
            for path in target_paths:
                if path.is_symlink():
                    raise RuntimeError(f"{error} Die neue Menü-Konfiguration ist ein symbolischer Link; "
                                       "der Rückwechsel wurde abgebrochen.") from error
                target_snapshots.append(path.read_text(encoding="utf-8") if path.exists() else None)
            if any(content is not None for content in target_snapshots):
                record["configs"][target] = target_snapshots
            for path, content in zip(self.paths(source, old_id), snapshots):
                if content is not None and not path.exists() and not path.is_symlink():
                    atomic_write(path, content)
            record["pending"] = entries[index]
            atomic_write(self.state_file, json.dumps(state))
            self.settings.set_enabled_applets(entries)
            record["last"] = entries[index]
            record["pending"] = None
            atomic_write(self.state_file, json.dumps(state))
            try:
                self.settings.wait_for_menu(source, old_id, target, new_id)
            except (RuntimeError, GLib.Error) as rollback_error:
                raise RuntimeError(f"{error} Rückwechsel nicht bestätigt: {rollback_error}. "
                                   "Die Menü-Einstellungen sind gesichert.") from error
            raise RuntimeError(f"{error} Das vorherige Menü wurde wiederhergestellt.") from error
