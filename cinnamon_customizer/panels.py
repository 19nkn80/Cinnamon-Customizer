"""Per-panel thickness with a recoverable, narrowly scoped reset."""

import json
import re

from .backend import atomic_write


def parse_panels(entries):
    panels = []
    seen = set()
    for entry in entries:
        match = re.fullmatch(r"([0-9]+):([0-9]+):(top|bottom|left|right)", entry)
        if not match or match[1] in seen:
            raise ValueError(f"Unbekannte oder doppelte Panel-Konfiguration: {entry}")
        seen.add(match[1])
        panels.append((match[1], int(match[2]), match[3]))
    return panels


def size_entry(entries, panel_id):
    matches = [entry for entry in entries if entry.split(":", 1)[0] == panel_id]
    if len(matches) > 1 or (matches and not re.fullmatch(r"[0-9]+:[0-9]+", matches[0])):
        raise ValueError(f"Ungültige oder doppelte Größenangabe für Panel {panel_id}.")
    return matches[0] if matches else None


def replace_size(entries, panel_id, value):
    size_entry(entries, panel_id)
    result = [entry for entry in entries if entry.split(":", 1)[0] != panel_id]
    if value is not None:
        result.append(value)
    return result


def matches_record(current, record):
    return current in (record["original"], record["last"]) or (
        record["pending"] is not None and current == record["pending"]
    )


class PanelSizeManager:
    def __init__(self, settings, state_dir, backup):
        self.settings = settings
        self.state_file = state_dir / "panel-sizes.json"
        self.backup = backup

    def panels(self):
        return parse_panels(self.settings.get_panels())

    def size(self, panel_id):
        entry = size_entry(self.settings.get_panel_sizes(), panel_id)
        return int(entry.split(":")[1]) if entry else 40

    def state(self):
        if not self.state_file.exists():
            return {}
        with self.state_file.open(encoding="utf-8") as file:
            state = json.load(file)
        if not isinstance(state, dict):
            raise ValueError("Die Panel-Wiederherstellungsdaten sind beschädigt.")
        for panel_id, values in state.items():
            if not isinstance(panel_id, str) or not re.fullmatch(r"[0-9]+", panel_id):
                raise ValueError("Die Panel-Wiederherstellungsdaten sind beschädigt.")
            if not isinstance(values, dict) or set(values) != {"original", "last", "pending"}:
                raise ValueError("Die Panel-Wiederherstellungsdaten sind beschädigt.")
            for value in values.values():
                if value is not None and (not isinstance(value, str)
                                          or not re.fullmatch(re.escape(panel_id) + r":[0-9]+", value)):
                    raise ValueError("Die Panel-Wiederherstellungsdaten sind beschädigt.")
        return state

    def save_state(self, state):
        atomic_write(self.state_file, json.dumps(state))

    def apply(self, panel_id, size):
        if panel_id not in {panel[0] for panel in self.panels()}:
            raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
        if isinstance(size, bool) or not isinstance(size, int) or not 20 <= size <= 60:
            raise ValueError("Die Panelgröße muss zwischen 20 und 60 liegen.")
        entries = self.settings.get_panel_sizes()
        current = size_entry(entries, panel_id)
        state = self.state()
        record = state.get(panel_id)
        if record and not matches_record(current, record):
            raise RuntimeError("Die Panelgröße wurde extern geändert und wird nicht überschrieben.")
        new_entry = f"{panel_id}:{size}"
        if current == new_entry:
            return
        self.backup()
        if record is None:
            record = {"original": current, "last": current, "pending": None}
            state[panel_id] = record
        record["pending"] = new_entry
        self.save_state(state)
        self.settings.set_panel_sizes(replace_size(entries, panel_id, new_entry))
        record["last"] = new_entry
        record["pending"] = None
        self.save_state(state)

    def reset(self, panel_id):
        state = self.state()
        record = state.get(panel_id)
        if record is None:
            raise RuntimeError("Für dieses Panel ist keine ursprüngliche Größe gespeichert.")
        entries = self.settings.get_panel_sizes()
        current = size_entry(entries, panel_id)
        if not matches_record(current, record):
            raise RuntimeError("Die Panelgröße wurde extern geändert und wird nicht überschrieben.")
        if current != record["original"]:
            self.backup()
            self.settings.set_panel_sizes(replace_size(entries, panel_id, record["original"]))
        del state[panel_id]
        self.save_state(state)


ZONES = ("left", "center", "right")
APPLET_ENTRY = re.compile(r"(panel[0-9]+):(left|center|right):([0-9]+):(.+)")


def align_entries(entries, panel_id, zone):
    """Move every applet of one panel into a zone, keeping their visual order."""
    if zone not in ZONES:
        raise ValueError("Unbekannte Zone.")
    prefix = f"panel{panel_id}"
    own = []
    for index, entry in enumerate(entries):
        match = APPLET_ENTRY.fullmatch(entry)
        if match and match[1] == prefix:
            own.append((ZONES.index(match[2]), int(match[3]), index, match[4]))
    own.sort()
    result = list(entries)
    for order, (_zone, _old, index, rest) in enumerate(own):
        result[index] = f"{prefix}:{zone}:{order}:{rest}"
    return result


def panel_entries(entries, panel_id):
    prefix = f"panel{panel_id}:"
    return [entry for entry in entries if entry.startswith(prefix)]


def matching_applet_layout(current, saved):
    if len(current) != len(saved):
        return False
    menus = {"menu@cinnamon.org", "classic-menu@fredcw"}
    for now, old in zip(current, saved):
        if now == old:
            continue
        left, right = now.split(":"), old.split(":")
        if (len(left) not in (5, 6) or len(left) != len(right)
                or left[:3] != right[:3] or left[3] not in menus or right[3] not in menus
                or not left[4].isdigit() or not right[4].isdigit() or left[5:] != right[5:]):
            return False
    return True


class AppletZoneManager:
    def __init__(self, settings, state_dir, backup):
        self.settings = settings
        self.state_file = state_dir / "applet-zones.json"
        self.backup = backup

    def state(self):
        if not self.state_file.exists():
            return {}
        with self.state_file.open(encoding="utf-8") as file:
            state = json.load(file)
        if not isinstance(state, dict) or not all(
                isinstance(key, str) and re.fullmatch(r"[0-9]+", key) and isinstance(value, dict)
                and set(value) == {"original", "last"}
                and all(isinstance(v, list) and all(isinstance(e, str) for e in v) for v in value.values())
                and len(value["original"]) == len(value["last"])
                for key, value in state.items()):
            raise ValueError("Die Applet-Wiederherstellungsdaten sind beschädigt.")
        return state

    def zone(self, panel_id):
        """Zone shared by all applets of the panel, or None if mixed or empty."""
        zones = {APPLET_ENTRY.fullmatch(e)[2] for e in panel_entries(self.settings.get_enabled_applets(), panel_id)
                 if APPLET_ENTRY.fullmatch(e)}
        return zones.pop() if len(zones) == 1 else None

    def apply(self, panel_id, zone):
        if panel_id not in {panel[0] for panel in parse_panels(self.settings.get_panels())}:
            raise ValueError("Das ausgewählte Panel ist nicht mehr vorhanden.")
        entries = self.settings.get_enabled_applets()
        current = panel_entries(entries, panel_id)
        if not current:
            raise ValueError("Dieses Panel enthält keine Applets.")
        state = self.state()
        record = state.get(panel_id)
        if record and not matching_applet_layout(current, record["last"]):
            raise RuntimeError("Die Applet-Anordnung wurde extern geändert und wird nicht überschrieben.")
        updated = align_entries(entries, panel_id, zone)
        if updated == entries:
            return
        self.backup()
        if record is None:
            record = state[panel_id] = {"original": current, "last": current}
        record["last"] = panel_entries(updated, panel_id)
        atomic_write(self.state_file, json.dumps(state))
        self.settings.set_enabled_applets(updated)

    def reset(self, panel_id):
        state = self.state()
        record = state.get(panel_id)
        if record is None:
            return
        entries = self.settings.get_enabled_applets()
        current = panel_entries(entries, panel_id)
        if not matching_applet_layout(current, record["last"]):
            raise RuntimeError("Die Applet-Anordnung wurde extern geändert und wird nicht überschrieben.")
        original = []
        for old, last, now in zip(record["original"], record["last"], current):
            parts = old.split(":")
            current_parts = now.split(":")
            last_parts = last.split(":")
            menus = {"menu@cinnamon.org", "classic-menu@fredcw"}
            if (len(parts) >= 5 and len(last_parts) >= 5 and len(current_parts) >= 5
                    and parts[3] in menus and last_parts[3] in menus and current_parts[3] in menus):
                parts[3:5] = current_parts[3:5]
                old = ":".join(parts)
            original.append(old)
        original = iter(original)
        self.backup()
        restored = [next(original) if entry in current else entry for entry in entries]
        self.settings.set_enabled_applets(restored)
        del state[panel_id]
        atomic_write(self.state_file, json.dumps(state))
