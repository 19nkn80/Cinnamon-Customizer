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
