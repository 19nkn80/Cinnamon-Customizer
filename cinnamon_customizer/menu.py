"""Install and switch Cinnamon menus while preserving per-instance settings."""

import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from urllib.error import URLError
from urllib.request import urlopen
import zipfile

from gi.repository import GLib

from .backend import atomic_write
from .panels import parse_panels


STANDARD_MENU = "menu@cinnamon.org"
CLASSIC_MENU = "classic-menu@fredcw"
MENU_UUIDS = (STANDARD_MENU, CLASSIC_MENU)
CLASSIC_URL = "https://cinnamon-spices.linuxmint.com/files/applets/classic-menu@fredcw.zip"
CATALOG_URL = "https://cinnamon-spices.linuxmint.com/json/applets.json"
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


def install_classic(data_home, data_dirs, version):
    version_match = re.match(r"^(\d+)\.(\d+)", version)
    if not version_match or tuple(map(int, version_match.groups())) < (6, 6):
        raise RuntimeError("Classic Menu unterstützt Cinnamon 6.6 oder neuer.")
    cinnamon_version = tuple(map(int, version_match.groups()))
    roots = [Path(data_home), *(Path(directory) for directory in data_dirs)]

    def usable(applet):
        if (applet / "applet.js").is_file():
            return True
        return any(re.fullmatch(r"\d+\.\d+", child.name)
                   and tuple(map(int, child.name.split("."))) <= cinnamon_version
                   and (child / "applet.js").is_file() for child in applet.iterdir())

    for root in roots:
        applet = root / "cinnamon" / "applets" / CLASSIC_MENU
        if applet.exists() or applet.is_symlink():
            if not (applet / "metadata.json").is_file():
                raise RuntimeError("Das installierte Classic Menu ist unvollständig; es wird nicht überschrieben.")
            with (applet / "metadata.json").open(encoding="utf-8") as file:
                metadata = json.load(file)
            if not isinstance(metadata, dict) or metadata.get("uuid") != CLASSIC_MENU or not usable(applet):
                raise RuntimeError("Das installierte Classic Menu hat eine ungültige Kennung.")
            return

    root = roots[0] / "cinnamon" / "applets"
    root.mkdir(parents=True, exist_ok=True)
    try:
        with urlopen(CATALOG_URL, timeout=30) as response:
            catalog_data = response.read(5 * 1024 * 1024 + 1)
        if len(catalog_data) > 5 * 1024 * 1024:
            raise RuntimeError("Der Cinnamon-Spices-Katalog ist zu groß.")
        catalog = json.loads(catalog_data)
        entry = catalog.get(CLASSIC_MENU) if isinstance(catalog, dict) else None
        if (not isinstance(entry, dict) or entry.get("file") != "/files/applets/classic-menu@fredcw.zip"
                or type(entry.get("last_edited")) is not int or entry["last_edited"] <= 0):
            raise RuntimeError("Der Cinnamon-Spices-Katalog enthält keine gültigen Classic-Menu-Daten.")
        with urlopen(CLASSIC_URL, timeout=30) as response:
            archive = response.read(5 * 1024 * 1024 + 1)
        if len(archive) > 5 * 1024 * 1024:
            raise RuntimeError("Das Classic-Menu-Archiv ist zu groß.")
        with tempfile.TemporaryDirectory(prefix=".classic-menu-", dir=root) as temp:
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                members = bundle.infolist()
                if len(members) > 500 or sum(member.file_size for member in members) > 10 * 1024 * 1024:
                    raise RuntimeError("Das entpackte Classic Menu ist zu groß.")
                names = set()
                for member in members:
                    path = PurePosixPath(member.filename)
                    mode = member.external_attr >> 16
                    if (not path.parts or path.parts[0] != CLASSIC_MENU
                            or ".." in path.parts or path.is_absolute()
                            or member.filename in names
                            or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR))):
                        raise RuntimeError("Das Classic-Menu-Archiv enthält einen ungültigen Eintrag.")
                    names.add(member.filename)
                bundle.extractall(temp)
            source = Path(temp) / CLASSIC_MENU
            metadata = json.loads((source / "metadata.json").read_text(encoding="utf-8"))
            if not isinstance(metadata, dict) or metadata.get("uuid") != CLASSIC_MENU or not usable(source):
                raise RuntimeError("Das Classic-Menu-Archiv ist unvollständig.")
            metadata["last-edited"] = entry["last_edited"]
            atomic_write(source / "metadata.json", json.dumps(metadata, indent=4))
            target = root / CLASSIC_MENU
            if target.exists() or target.is_symlink():
                raise RuntimeError("Classic Menu wurde zwischenzeitlich installiert; bitte erneut versuchen.")
            os.rename(source, target)
    except (OSError, URLError, zipfile.BadZipFile) as error:
        raise RuntimeError(f"Classic Menu konnte nicht installiert werden: {error}") from error


class MenuManager:
    def __init__(self, settings, state_dir, backup, home, config_home, data_home, data_dirs):
        self.settings = settings
        self.state_file = Path(state_dir) / "menu-configurations.json"
        self.backup = backup
        self.config_roots = (Path(config_home) / "cinnamon" / "spices",
                             Path(home) / ".cinnamon" / "configs")
        self.data_home = data_home
        self.data_dirs = data_dirs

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
        return menu_entry(self.settings.get_enabled_applets(), panel_id)[1][4]

    def paths(self, uuid, instance_id):
        return [root / uuid / f"{instance_id}.json" for root in self.config_roots]

    def switch(self, panel_id, target):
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
        if target == CLASSIC_MENU:
            install_classic(self.data_home, self.data_dirs, self.settings.cinnamon_version())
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
