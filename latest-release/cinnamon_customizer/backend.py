"""Theme generation and reversible preview management."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone


THEME_PREFIX = "Cinnamon-Customizer-"
MARKER = "/* Cinnamon Customizer: panel background */"


def theme_directories(home, data_home, data_dirs):
    yield Path(data_home) / "themes"
    yield Path(home) / ".themes"
    for directory in data_dirs:
        yield Path(directory) / "themes"


def find_theme(name, home, data_home, data_dirs):
    if name and (name in (".", "..") or "/" in name or "\x00" in name):
        raise ValueError("Ungültiger Cinnamon-Theme-Name.")
    if name:
        for root in theme_directories(home, data_home, data_dirs):
            candidate = root / name / "cinnamon"
            if (candidate / "cinnamon.css").is_file():
                return candidate
        raise FileNotFoundError(f"Cinnamon-Theme '{name}' wurde nicht gefunden.")
    for root in data_dirs:
        candidate = Path(root) / "cinnamon" / "theme"
        if (candidate / "cinnamon.css").is_file():
            return candidate
    raise FileNotFoundError("Das Cinnamon-Standardtheme wurde nicht gefunden.")


def generate_css(base_css, color, opacity):
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Die Farbe muss dem Format #RRGGBB entsprechen.")
    if isinstance(opacity, bool) or not isinstance(opacity, int) or not 0 <= opacity <= 100:
        raise ValueError("Die Deckkraft muss zwischen 0 und 100 liegen.")
    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return (
        base_css.rstrip() + "\n\n" + MARKER + "\n"
        "#panel.panel-top, #panel.panel-bottom, #panel.panel-left, #panel.panel-right {\n"
        f"  background-color: rgba({red}, {green}, {blue}, {opacity / 100:.2f});\n"
        "  background-image: none;\n"
        "  background-gradient-direction: none;\n"
        "}\n"
    )


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix=".cinnamon-customizer-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


class PreviewManager:
    def __init__(self, settings, reload_theme, home, data_home, data_dirs, state_home,
                 dump=None):
        self.settings = settings
        self.reload_theme = reload_theme
        self.home = Path(home)
        self.data_home = Path(data_home)
        self.data_dirs = list(data_dirs)
        self.state_dir = Path(state_home) / "cinnamon-customizer"
        self.state_file = self.state_dir / "preview.json"
        self.dump = dump or self._dump_dconf

    @staticmethod
    def _dump_dconf():
        result = subprocess.run(
            ["dconf", "dump", "/org/cinnamon/"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        return result.stdout

    def backup(self):
        content = self.dump()
        directory = self.state_dir / "backups"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        fd, name = tempfile.mkstemp(prefix=f"{stamp}-", suffix=".dconf", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
        except Exception:
            os.unlink(name)
            raise
        return Path(name)

    def state(self):
        if not self.state_file.exists():
            return None
        with self.state_file.open(encoding="utf-8") as file:
            state = json.load(file)
        if (not isinstance(state, dict)
                or not isinstance(state.get("original"), str)
                or not isinstance(state.get("theme"), str)
                or not re.fullmatch(r"Cinnamon-Customizer-[A-Za-z0-9_-]+", state["theme"])):
            raise ValueError("Die Vorschauverwaltung ist beschädigt; keine Änderung vorgenommen.")
        return state

    def values(self):
        state = self.state()
        if state is None:
            return None
        path = self.home / ".themes" / state["theme"] / "cinnamon" / "cinnamon.css"
        css = path.read_text(encoding="utf-8")
        match = re.search(
            re.escape(MARKER) + r".*?background-color: rgba\((\d+), (\d+), (\d+), (0\.\d{2}|1\.00)\);",
            css, re.DOTALL,
        )
        if not match or any(int(part) > 255 for part in match.group(1, 2, 3)):
            raise ValueError("Die gespeicherte Theme-Vorschau konnte nicht gelesen werden.")
        return "#{:02x}{:02x}{:02x}".format(*(int(part) for part in match.group(1, 2, 3))), round(float(match[4]) * 100)

    def apply(self, color, opacity):
        generate_css("", color, opacity)
        current = self.settings.get_theme()
        state = self.state()
        if state and current not in (state["theme"], state["original"]):
            raise RuntimeError("Das Theme wurde extern geändert. Erst die Vorschau zurücksetzen.")
        self.backup()
        if state is None:
            source = find_theme(current, self.home, self.data_home, self.data_dirs)
            root = self.home / ".themes"
            root.mkdir(parents=True, exist_ok=True)
            target = Path(tempfile.mkdtemp(prefix=THEME_PREFIX, dir=root))
            state = {"original": current, "theme": target.name}
            try:
                shutil.copytree(source, target / "cinnamon", symlinks=False)
                base_css = (target / "cinnamon" / "cinnamon.css").read_text(encoding="utf-8")
                atomic_write(target / "base.css", base_css)
                atomic_write(target / "cinnamon" / "cinnamon.css", generate_css(base_css, color, opacity))
                atomic_write(self.state_file, json.dumps(state, ensure_ascii=False))
            except Exception:
                shutil.rmtree(target)
                raise
        target = self.home / ".themes" / state["theme"]
        css_path = target / "cinnamon" / "cinnamon.css"
        base_css = (target / "base.css").read_text(encoding="utf-8")
        previous_css = css_path.read_text(encoding="utf-8")
        atomic_write(css_path, generate_css(base_css, color, opacity))
        try:
            if current != state["theme"]:
                self.settings.set_theme(state["theme"])
            self.reload_theme()
        except Exception as error:
            try:
                atomic_write(css_path, previous_css)
                if current != state["theme"]:
                    self.settings.set_theme(current)
                self.reload_theme()
            except Exception as rollback_error:
                raise RuntimeError(f"Vorschau fehlgeschlagen: {error}; Rücknahme fehlgeschlagen: {rollback_error}") from error
            raise

    def reset(self):
        state = self.state()
        if state is None:
            raise RuntimeError("Es gibt keine gespeicherte Vorschau zum Zurücksetzen.")
        current = self.settings.get_theme()
        if current not in (state["theme"], state["original"]):
            raise RuntimeError("Das Theme wurde extern geändert; es wird nicht überschrieben.")
        self.backup()
        try:
            if current != state["original"]:
                self.settings.set_theme(state["original"])
            self.reload_theme()
        except Exception as error:
            try:
                if current != state["original"]:
                    self.settings.set_theme(current)
                self.reload_theme()
            except Exception as rollback_error:
                raise RuntimeError(f"Zurücksetzen fehlgeschlagen: {error}; Rücknahme fehlgeschlagen: {rollback_error}") from error
            raise
        self.state_file.unlink()
