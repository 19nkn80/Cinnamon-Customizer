# Cinnamon Customizer

Eine GTK-4-Anwendung, mit der du Cinnamon-Panels und den Desktop-Hintergrund
anpassen kannst.

## Funktionen

- **Panel&Dock:** Farbe, Deckkraft, Größe, Rundung, Dock-Länge und Randabstand
  live anpassen. Optional bleibt Platz für maximierte Fenster frei.
- **Desktop Hintergrund:** Bilder auswählen, hinzufügen und entfernen.
  Originaldateien bleiben erhalten; die Anwendung verwaltet eigene Kopien.

Beim Ziehen ändert die Cinnamon-Erweiterung das Panel direkt, ohne das Theme
ständig neu zu laden. Kurze native Übergänge verbinden die Vorschauwerte.
Gespeichert wird nach dem Loslassen bzw. einer kurzen
Eingabepause. Applet-Größen und der Platz für maximierte Fenster werden erst
dann angepasst.

## Voraussetzungen

- Eine laufende Cinnamon-Sitzung mit den Cinnamon-GSettings-Schemas
- Python 3, PyGObject, GTK 4 und `dconf`
- Git zum Klonen oder `unzip` zum Entpacken des Archivs

Die Panel-Live-Vorschau und Dock-Erweiterung unterstützen derzeit **Cinnamon 6.6** und wurden unter X11
getestet. Wayland und andere Cinnamon-Versionen sind nicht verifiziert.
Für die Dock-Funktion muss das automatische Ausblenden des Panels ausgeschaltet
sein.

## Abhängigkeiten installieren

In einer bereits eingerichteten Cinnamon-Installation:

**Linux Mint / Ubuntu:**

```sh
sudo apt install python3 python3-gi gir1.2-gtk-4.0 dconf-cli git
```

**Fedora:**

```sh
sudo dnf install python3 python3-gobject gtk4 dconf git
```

**Arch Linux:**

```sh
sudo pacman -S --needed python python-gobject gtk4 dconf git
```

## Installation und Start

Das Projekt herunterladen und aus dem Projektordner starten:

```sh
git clone https://github.com/19nkn80/Cinnamon-Customizer.git
cd Cinnamon-Customizer
python3 -m cinnamon_customizer
```

Alternativ das [Release-ZIP](https://github.com/19nkn80/Cinnamon-Customizer/raw/refs/heads/main/latest-release/Cinnamon-Customizer.zip)
herunterladen und entpacken. Im entpackten Ordner lautet der Startbefehl
ebenfalls `python3 -m cinnamon_customizer`. Eine systemweite Installation ist
nicht erforderlich.

## Hinweise und Sicherungen

- Vor Änderungen an Cinnamon-Einstellungen wird ein dconf-Backup unter
  `${XDG_STATE_HOME:-~/.local/state}/cinnamon-customizer/backups/` angelegt.
  Ein vollständiges automatisches Einspielen des Backups ist noch nicht
  implementiert. Die flüchtige Vorschau erzeugt keine Zwischenstand-Backups.
  Gespeicherte Backups können persönliche Einstellungen enthalten.
- Beim ersten Ändern eines Panels wird die mitgelieferte
  Cinnamon-Erweiterung installiert und aktiviert.
  Beim Beenden oder Absturz verwirft sie ungespeicherte Vorschauwerte.
- **Panel- und Dock-Änderungen zurücksetzen** stellt die entsprechenden
  Einstellungen wieder her, verändert aber nicht den Desktop-Hintergrund.
  Die Dock-Erweiterung bleibt installiert und aktiviert und kann in Cinnamon
  deaktiviert werden.
- Beim Auswählen eines Hintergrundbildes wird eine laufende Diashow nur nach
  Bestätigung beendet. Beim Entfernen des aktiven Bildes wird nach Bestätigung
  zu einem einfarbigen Hintergrund gewechselt.

## Tests

```sh
python3 -m unittest discover -s tests -q
```
