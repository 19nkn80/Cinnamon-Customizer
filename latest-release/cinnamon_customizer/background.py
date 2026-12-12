"""Managed background images and safe Cinnamon background changes."""

import os
from pathlib import Path
import re
import shutil
import uuid

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio


IMAGE_NAME = re.compile(r"[0-9a-f]{32}-[\s\S]+")


def image_preview(path, width=160, height=90):
    return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), width, height, True)


class BackgroundManager:
    def __init__(self, settings, data_home, backup):
        self.settings = settings
        self.directory = Path(data_home) / "cinnamon-customizer" / "backgrounds"
        self.backup = backup

    def _check_directory(self):
        if self.directory.is_symlink() or (self.directory.exists() and not self.directory.is_dir()):
            raise RuntimeError("Das Hintergrundverzeichnis ist kein reguläres Verzeichnis.")

    def _check_image(self, path):
        path = Path(path)
        self._check_directory()
        if (path.parent != self.directory or not IMAGE_NAME.fullmatch(path.name)
                or path.is_symlink() or not path.is_file()):
            raise ValueError("Das Bild gehört nicht zur Hintergrundsammlung oder ist nicht verfügbar.")
        return path

    def images(self):
        self._check_directory()
        if not self.directory.exists():
            return []
        return sorted(
            (path for path in self.directory.iterdir()
             if IMAGE_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()),
            key=lambda path: path.name[33:].casefold(),
        )

    def add(self, source):
        source = Path(source)
        if not source.is_file():
            raise ValueError("Die ausgewählte Bilddatei ist nicht verfügbar.")
        try:
            source.name.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("Der Bilddateiname muss gültiges UTF-8 enthalten.") from error
        image_preview(source)
        self._check_directory()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Leave room for the ID and filesystem filename limits.
        name = os.fsencode(source.name)
        if len(name) > 200:
            raise ValueError("Der Bilddateiname ist zu lang.")
        target = self.directory / f"{uuid.uuid4().hex}-{source.name}"
        created = False
        try:
            with source.open("rb") as src, target.open("xb") as dst:
                created = True
                shutil.copyfileobj(src, dst)
            image_preview(target)
        except Exception as error:
            if created:
                try:
                    target.unlink()
                except OSError as cleanup_error:
                    raise RuntimeError(f"Bildimport fehlgeschlagen: {error}; Aufräumen fehlgeschlagen: {cleanup_error}") from error
            raise
        return target

    def is_active(self, path):
        uri = self.settings.picture_uri()
        return bool(uri) and Gio.File.new_for_uri(uri).equal(Gio.File.new_for_path(str(path)))

    def remove(self, path, clear_active=False):
        path = self._check_image(path)
        if not self.is_active(path):
            path.unlink()
            return
        if not clear_active:
            raise RuntimeError("Das aktive Hintergrundbild kann nur nach Bestätigung entfernt werden.")
        changes = []
        if self.settings.slideshow_enabled():
            changes.append(("slideshow", True, False))
        options = self.settings.picture_options()
        if options != "none":
            changes.append(("options", options, "none"))
        changes.append(("uri", self.settings.picture_uri(), ""))

        def delete():
            if self.is_active(path):
                raise RuntimeError("Das Bild wird noch als Hintergrund verwendet.")
            path.unlink()

        self._change_settings(changes, delete)

    def apply(self, path, stop_slideshow=False):
        path = self._check_image(path)
        image_preview(path)
        old_uri = self.settings.picture_uri()
        old_options = self.settings.picture_options()
        old_opacity = self.settings.picture_opacity()
        slideshow = self.settings.slideshow_enabled()
        if slideshow and not stop_slideshow:
            raise RuntimeError("Die Diashow läuft noch und muss zuerst bestätigt werden.")
        new_uri = Gio.File.new_for_path(str(path)).get_uri()
        changes = []
        if slideshow:
            changes.append(("slideshow", True, False))
        if old_options == "none":
            changes.append(("options", old_options, "zoom"))
        if old_opacity == 0:
            changes.append(("opacity", old_opacity, 100))
        if old_uri != new_uri:
            changes.append(("uri", old_uri, new_uri))
        self._change_settings(changes)

    def _change_settings(self, changes, after=None):
        if not changes and after is None:
            return
        for key, _old, _new in changes:
            self.settings.check_writable(key)
        self.backup()
        applied = []
        try:
            for key, old, new in changes:
                if self.settings.value(key) != old:
                    raise RuntimeError(f"Die Cinnamon-Einstellung {key} wurde zwischenzeitlich geändert.")
                applied.append((key, old, new))
                self.settings.set_value(key, new)
            if after is not None:
                after()
        except Exception as error:
            errors = []
            for key, old, new in reversed(applied):
                try:
                    current = self.settings.value(key)
                    if current == new:
                        self.settings.set_value(key, old)
                    elif current != old:
                        errors.append(f"{key} wurde extern geändert")
                except Exception as rollback_error:
                    errors.append(f"{key}: {rollback_error}")
            if errors:
                raise RuntimeError(f"Hintergrundwechsel fehlgeschlagen: {error}; Rücknahme fehlgeschlagen: {'; '.join(errors)}") from error
            raise
