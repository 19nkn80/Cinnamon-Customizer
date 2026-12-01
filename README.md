# Cinnamon Customizer

Ein GTK-3-Prototyp zur Anpassung von Cinnamon-Panels und Desktop-Hintergründen.
Er verwendet ein eigenes Cinnamon-Theme und kann pro Panel die Größe ändern.

## Start

Das Archiv `latest-release/Cinnamon-Customizer.zip` enthält die Anwendung,
Dokumentation und Tests. Nach dem Entpacken im entpackten Verzeichnis starten.

Voraussetzungen: eine laufende Cinnamon-Sitzung, Python 3, PyGObject, GTK 3,
die Cinnamon-GSettings-Schemas sowie `dconf`. Unter Linux Mint sind diese
normalerweise bereits installiert. Unter Fedora bzw. Arch heißen die Pakete
für die Python-Anbindung üblicherweise `python3-gobject` bzw. `python-gobject`;
GTK 3, Cinnamon und dconf müssen ebenfalls installiert sein. Der System-Python
ist sinnvoll, da eine virtuelle Umgebung PyGObject nicht unbedingt mitbringt.

Im Projektverzeichnis starten:

```sh
python3 -m cinnamon_customizer
```

Die Registerkarte **Panel&Dock** enthält die bisherigen Panel-Einstellungen.
Änderungen werden nach kurzer Verzögerung live angewendet. Farbe und Deckkraft
gelten für alle Panels. Die übrigen Regler betreffen das ausgewählte Panel:
Höhe bzw. Breite, Eckenrundung, Dock-Länge und Randabstand. Die Rundung folgt
zunächst dem Theme; sobald der Regler bewegt wird, gilt der eingestellte Wert.
Das Panel wird bei Verwendung der Dock-Regler mittig ausgerichtet. Die Option
**Platz für maximierte Fenster freihalten** bestimmt, ob Fenster den
Dock-Bereich überdecken dürfen. Kurze Panels können Applets abschneiden, wenn
deren Inhalt nicht hineinpasst.

**Panel- und Dock-Änderungen zurücksetzen** stellt die ursprüngliche Theme-Auswahl und
die durch diese Anwendung geänderten Panelgrößen wieder her und entfernt alle
Dock- und Rundungseinstellungen. Das funktioniert auch nach einem Neustart.
Extern geänderte Theme- oder Panelgrößen werden nicht überschrieben; wenn
nicht alles zurückgesetzt werden kann, zeigt die Anwendung die Fehler an.
Beim Schließen werden noch ausstehende Änderungen zuerst angewendet.

Unter **Desktop Hintergrund** zeigt die Anwendung den aktuellen Hintergrund
und eine Sammlung eigener Bilder. **Bild hinzufügen** kopiert eine lokale
Bilddatei in `${XDG_DATA_HOME:-~/.local/share}/cinnamon-customizer/backgrounds/`.
Ein Bild in der Sammlung auswählen und mit **Als Hintergrund verwenden**
anwenden; ein Doppelklick funktioniert ebenfalls. Eine laufende Diashow wird
nur nach Bestätigung beendet. Die Anwendung verwendet die vorhandene
Darstellungsart; bei ausgeschalteter Bildanzeige bzw. vollständig
transparentem Hintergrund aktiviert sie Zoom bzw. volle Deckkraft.
**Entfernen** löscht nach Bestätigung nur die verwaltete Kopie, nicht das
Original. Beim Entfernen des aktiven Bildes wird nach Bestätigung zu einem
einfarbigen Hintergrund gewechselt und gegebenenfalls die Diashow beendet.
Die Panel-/Dock-Rücksetzung verändert Hintergrundbilder nicht.

Die Größe entspricht dem Cinnamon-Bereich von 20–60 logischen Pixeln; die
tatsächliche Anzeige hängt unter anderem von der Bildschirm-Skalierung ab.
Die Eckenrundung betrifft den Panel-Hintergrund. Damit Applets die Rundung
nicht überdecken, erhalten die Panel-Enden bei aktivierter Rundung einen
Innenabstand; bei kurzen Panels bleibt dadurch weniger Platz für Applets.
Die Applets selbst behalten ihre eigenen Hintergründe.

Bei der ersten Änderung von Dock oder Ecken installiert und aktiviert die Anwendung die mitgelieferte
Erweiterung unter `$XDG_DATA_HOME/cinnamon/extensions/` (standardmäßig
`~/.local/share/cinnamon/extensions/`). Eine bekannte frühere Version wird
bei der nächsten Änderung von Dock oder Ecken aktualisiert und neu geladen;
unbekannte oder veränderte Dateien werden nicht
überschrieben. Die Erweiterung bleibt nach
dem Zurücksetzen installiert und aktiviert; sie kann über die
Cinnamon-Erweiterungsverwaltung deaktiviert werden. Dabei werden alle durch
sie angepassten Panels wieder normal angezeigt. Beim erneuten Aktivieren gelten
die noch gespeicherten Dock- und Ecken-Einstellungen wieder.

Für Programmstarter auf einer neuen leeren Leiste zuerst per Rechtsklick auf
die Leiste unter **Applets** den **Leistenstarter** hinzufügen. Anschließend
Programme aus dem Anwendungsmenü auf den Leistenstarter ziehen. Cinnamons
Menüpunkt „Zur Leiste hinzufügen“ verwendet dagegen den vorhandenen
Standard-Leistenstarter und wählt nicht automatisch die neue Leiste.

Die Dock-Erweiterung unterstützt derzeit **Cinnamon 6.6** und wurde unter X11
getestet; Wayland und andere Cinnamon-Versionen sind noch nicht verifiziert.
Für ein Dock muss die automatische Panel-Ausblendung ausgeschaltet sein. Wird
sie später aktiviert, stellt die Erweiterung das normale Layout wieder her und
meldet einen Fehler; die Dock-Einstellung bleibt gespeichert und wird wieder
angewendet, wenn die Ausblendung deaktiviert wird.

Die Deckkraft betrifft nur den Panel-Hintergrund, nicht Text oder Applets.
Die Vorschau ersetzt die Hintergrundfarbe und ein etwaiges Hintergrundbild bzw.
den Farbverlauf des Panels; sie bewahrt nicht die ursprüngliche Panel-Farbe.
Themen mit besonders spezifischen Zustandsregeln oder Applets mit eigenen
Hintergründen können anders aussehen.

Tests:

```sh
python3 -m unittest discover -s tests -v
```

Optionale Integrationstests mit einer X11-Sitzung (für den Dock-Test auch
`Xephyr` und Cinnamon):

```sh
dbus-run-session -- env GSETTINGS_BACKEND=memory python3 tests/dock_integration.py
dbus-run-session -- env GSETTINGS_BACKEND=memory python3 tests/live_ui_integration.py
```

Die Tests verwenden temporäre Benutzerverzeichnisse und verändern die
Einstellungen der laufenden Sitzung nicht.

## Projektstruktur

```text
cinnamon_customizer/
  __main__.py    Startpunkt
  app.py         GTK-Oberfläche und Vorschau-Steuerung
  backend.py     Theme-Suche, CSS-Generierung, Backup und Wiederherstellung
  background.py  Bildkopien und sichere Hintergrundwechsel
  panels.py      Panel-Auswahl und reversible Größenänderung
  dock.py        Installation und Konfiguration der Dock-Erweiterung
  extension/     Mitgelieferte Cinnamon-Erweiterung
  system.py      Gio.Settings und Cinnamon-D-Bus-Adapter
tests/
  test_backend.py
  test_background.py
  test_panels.py
  test_dock.py
  dock_integration.py
  live_ui_integration.py
README.md
```

Für den weiteren Ausbau können getrennte Module für Panel-Layout, Profile,
Archivvalidierung, GTK-Overrides und Versionserkennung ergänzt werden. Die
Oberfläche sollte ausschließlich über Backend-Dienste darauf zugreifen.

## Architektur und Sicherheitskonzept

1. `org.cinnamon.theme` / `name` bestimmt das aktive **Cinnamon-Shell-Theme**.
   Die Auflösung folgt Cinnamon: `$XDG_DATA_HOME/themes`, `~/.themes`,
   anschließend `themes` in `$XDG_DATA_DIRS`. Ein leerer Name steht für das
   Cinnamon-Standardtheme unter `cinnamon/theme` in den Systemdatenpfaden.
   Ist ein benanntes Theme nicht auffindbar, bricht der MVP sichtbar ab.
   `org.cinnamon.desktop.interface` / `gtk-theme` bezeichnet dagegen das
   GTK-Anwendungstheme und wird vom MVP nicht verändert.
2. Der gesamte `cinnamon`-Ordner des aktiven Themes wird inklusive Ressourcen
   in ein eindeutig benanntes Theme unter `~/.themes/` kopiert. Ein angehängter
   CSS-Block überschreibt den Panel-Hintergrund; jede Änderung basiert erneut
   auf der unveränderten Kopie der Ausgangs-CSS. Der CSS-Parser und spezifische
   Selektoren können sich zwischen Cinnamon-Versionen und Themes unterscheiden.
3. Vor jeder Anwendung und Wiederherstellung erstellt `dconf dump /org/cinnamon/`
   ein privates Backup unter
   `${XDG_STATE_HOME:-~/.local/state}/cinnamon-customizer/backups/`.
   Ein fehlgeschlagenes Backup verhindert die Änderung. Diese Dateien können
   persönliche Einstellungen enthalten; sie werden nicht automatisch gelöscht.
4. Der Originalname und der Name des erzeugten Themes werden für die
   Wiederherstellung persistent gespeichert. `Gio.Settings` setzt das neue
   Theme; anschließend ruft der Adapter `org.Cinnamon.ReloadTheme` auf
   `/org/Cinnamon` im Sitzungsbus auf. Es wird weder Cinnamon neugestartet noch
   werden Anwendungen beendet. Ist die Methode auf einer Cinnamon-Version nicht
   verfügbar, wird ein Fehler angezeigt und eine Rücknahme versucht.
5. Beim Zurücksetzen des Themes wird nur die vom MVP veränderte Theme-Auswahl
   wiederhergestellt, **nicht** das gesamte dconf-Backup eingespielt. Dadurch
   gehen zwischenzeitlich geänderte Panel- oder andere Cinnamon-Einstellungen
   nicht verloren. Ein vollständiger Restore ist noch nicht implementiert.
   Bei einem zwischenzeitlich extern ausgewählten Theme verweigert der MVP
   Anwenden und Zurücksetzen, um dieses nicht zu überschreiben. Um die alte
   Vorschau zu beenden, zuerst über Cinnamon-Einstellungen wieder das vom MVP
   erzeugte Theme oder das ursprüngliche Theme auswählen, dann zurücksetzen.
6. CSS und Status werden atomar geschrieben. Bei einem Fehler beim Anwenden
   oder Laden erfolgt eine bestmögliche Rücknahme; schlägt auch diese fehl,
   werden beide Fehler angezeigt. Der Status bleibt für eine erneute
   Wiederherstellung erhalten. Kopierte Themes bleiben nach dem Zurücksetzen
   als Dateien erhalten und können später manuell entfernt werden.
7. Panelgrößen werden über `org.cinnamon` / `panels-height` einzeln gesetzt,
   ohne andere Panels zu verändern. Auch dabei wird vor einer tatsächlichen
   Änderung ein dconf-Backup erstellt. Die ursprüngliche Größenangabe und ein
   Wiederherstellungsjournal liegen unter `panel-sizes.json` im Zustandsordner.
   Wurde die Größe zwischenzeitlich extern geändert, verweigert die Anwendung
   weitere Änderungen bzw. das Zurücksetzen, um diese nicht zu überschreiben.
8. Die Dock-Erweiterung verwaltet Panel-Geometrie, Eckenrundung pro Panel und optional eine zusätzliche
   Arbeitsflächenreservierung. Bei verkürzten oder abgesetzten Panels korrigiert
   sie außerdem die Position von Cinnamon-Kontextmenüs relativ zum Panel.
   Die unsichtbare Arbeitsflächenreservierung nimmt nicht an der Zielsuche
   für Ziehaktionen teil.
   Ihre Einstellungen liegen in `dock-layout.json`
   im Zustandsordner. Die Anwendung wartet nach Änderungen auf eine Rückmeldung
   der Erweiterung; bei fehlender Rückmeldung bleibt die Einstellung gespeichert
   und    könnte später noch wirksam werden. Ein bereits vorhandener Inline-Stil wird
   erhalten und beim Zurücksetzen wiederhergestellt. Das Dock nutzt interne Cinnamon-APIs,
   deshalb ist es derzeit auf die getestete Version 6.6 begrenzt.
9. Hintergrundbild und Diashow werden über `org.cinnamon.desktop.background`
   und `org.cinnamon.desktop.background.slideshow` geändert. Vor Änderungen
   an diesen Einstellungen wird ebenfalls ein dconf-Backup erstellt. Falls
   ein Wechsel oder das Entfernen der aktiven Bildkopie fehlschlägt, werden
   eigene Änderungen bestmöglich zurückgenommen; zwischenzeitliche externe
   Änderungen werden dabei nicht überschrieben.

Der MVP benutzt keine X11-spezifischen Steuerbefehle. Wayland wurde noch nicht
getestet; insbesondere die Dock-Erweiterung ist dort nicht verifiziert.
`ReloadTheme` bestätigt lediglich den Aufruf; Cinnamon kann bei fehlerhafter
CSS intern auf ein Fallback zurückfallen, ohne dies über D-Bus zu melden.

## Nächste Ausbaustufen

- Cinnamon-Versionen und tatsächliche D-Bus-Fähigkeiten erkennen; CSS möglichst
  vor dem Umschalten mit dem Cinnamon-Parser prüfen und Fehler anzeigen.
- Weitere CSS-Regler, GTK-3-/GTK-4-Overrides und eine klare Trennung zwischen
  Shell- und Anwendungstheme.
- Panel- und Applet-Layout über die jeweils vorhandenen Schemas verwalten,
  inklusive Versionsprüfung und gezieltem Backup der betroffenen Schlüssel.
- Versionierte Profile mit sicherem Archivimport (Pfadprüfung, Größenlimits,
  keine ungeprüften Symlinks) und Export; vollständige, ausdrücklich bestätigte
  Wiederherstellung ausgewählter Backups.
- Integrationstests in isolierten Cinnamon-X11- und Wayland-Sitzungen.
