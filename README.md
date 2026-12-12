# Cinnamon Customizer

Eine GTK-4-Anwendung, mit der du Cinnamon-Panels und den Desktop-Hintergrund
anpassen kannst.

Aktuelle Version: **0.3**

## Funktionen

- **Panel&Dock:** Farbe, Deckkraft, Größe, Rundung, Dock-Länge und Randabstand
  live anpassen. Optional bleibt Platz für maximierte Fenster frei.
- **Classic Menu:** Eigener Tab mit Panel-Auswahl und Umschalter zwischen modernem und
  integriertem klassischem Menü. Hier lassen sich auch Menügröße und
  Menüabstand einstellen; ein zusätzliches Applet ist nicht nötig.
- **Desktop Hintergrund:** Bilder auswählen, hinzufügen und entfernen.
  Originaldateien bleiben erhalten; die Anwendung verwaltet eigene Kopien.

## Neuerungen in 0.3

- **Integrierte klassische Menüansicht:** Suche, Kategorien, Favoriten,
  Anwendungsstart und Sitzungsaktionen über die Customizer-Erweiterung.
  Suchfeld, linksbündige Listen und eine scrollbare Favoritenleiste verwenden
  das aktive Cinnamon-Theme. Die Kategorien stammen aus dem Cinnamon-Menü;
  Orte und zuletzt verwendete Dateien sind ebenfalls erreichbar.
- **Klassische Menügröße:** Das Menü bleibt beim Wechsel der Kategorien
  gleich groß. Die Größe lässt sich pro Panel über Breite und Höhe im
  Customizer oder durch Ziehen am Eckgriff des geöffneten Menüs ändern.
  Sie wird gespeichert und bei kleinen Bildschirmen auf den verfügbaren
  Platz begrenzt.
- **Spaltenbreiten:** Die Trennlinien im klassischen Menü lassen sich ziehen.
  Die Breiten werden pro Panel gespeichert und bei einem kleineren Menü
  vorübergehend angepasst, damit die Anwendungsliste sichtbar bleibt.
- **Migration:** Ein vorhandenes Classic-Menu-Applet wird beim Menüwechsel durch
  das Cinnamon-Menü ersetzt. Die Konfigurationen beider Applets werden gesichert.
  Die klassische Ansicht ist ein eigenständiger, vereinfachter Nachbau:
  Einstellungen und Funktionen des alten Applets werden nicht vollständig
  übernommen.

## Neuerungen in 0.2

- **Menüwechsel:** Zwischen dem aktuellen Cinnamon-Menü und dem klassischen
  Menü wechseln (damals über das separat installierte Classic-Menu-Applet).
- **Menü-Einstellungen:** Die Konfigurationen beider Menüs werden separat
  gesichert und beim Zurückwechseln wiederhergestellt.
- **Panel-Anordnung:** Der Menüwechsel erhält die Position und berücksichtigt
  die Applet-Ausrichtung und den eingestellten Menüabstand.

## Neuerungen in 0.1

- **GTK 4:** Die Oberfläche wurde auf GTK 4 umgestellt.
- **Flüssigere Live-Vorschau:** Regler wirken direkt auf das Panel, ohne das
  Theme neu zu laden; Übergänge sind animiert, gespeichert wird nach dem
  Loslassen.
- **Panel-Höhe/-Breite und Dock:** Größe, Eckenrundung, Dock-Länge,
  Randabstand und Platz für maximierte Fenster.
- **Applet-Ausrichtung:** Alle Applets eines Panels lassen sich links, mittig
  oder rechts ausrichten. „Standard“ stellt die ursprüngliche Anordnung wieder
  her.
- **Abstände der Gruppen:** Menü, Fensterliste/Starter und Systembereich
  (Netzwerk, Lautstärke, Uhr …) erhalten je einen einstellbaren Abstand.
- **Symbolabstand:** Ein Regler für den Abstand zwischen den Symbolen.
- **Fenster-Buttons:** Ein Regler für den Abstand zwischen den Buttons der
  Fensterliste.
- **Hintergrund-Tab:** Neu gestaltet, mit Vorschau des Bildes im Programm und
  des ausgewählten Bildes. Ein Klick wählt nur aus; gesetzt wird das Bild erst
  mit „Als Desktop-Hintergrund verwenden“.
- **Bilder hinzufügen:** Mehrere Dateien oder ganze Ordner (nicht rekursiv)
  gleichzeitig; Nicht-Bilder werden übersprungen. Der zuletzt verwendete
  Ordner wird gemerkt.
- **Stabilität:** Absturz beim Öffnen des Dateidialogs behoben; zuverlässigeres
  Aktualisieren der Panel-Erweiterung.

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
Die integrierte klassische Menüansicht benötigt ebenfalls Cinnamon 6.6.
Getestet mit **Linux Mint 22.3 (Zena)** und **Cinnamon 6.6.9** unter X11.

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
- Die klassische Ansicht verwendet das vorhandene Cinnamon-Menü-Applet und
  die Customizer-Erweiterung, benötigt aber keinen Download und kein separates
  Classic-Menu-Applet. Die Einstellungen des modernen Menüs bleiben beim
  Umschalten erhalten. Bei der Migration eines alten Classic-Menu-Applets werden
  dessen Einstellungen unter
  `${XDG_STATE_HOME:-~/.local/state}/cinnamon-customizer/menu-configurations.json`
  gesichert, aber nicht vollständig in den Nachbau übertragen. Die Sicherung
  kann persönliche Einstellungen enthalten. Die Panel-Zurücksetzung verändert
  nicht die gewählte Menüvariante.
- Der Menüwechsel setzt genau ein unterstütztes Menü-Applet im ausgewählten
  Panel voraus. Bei extern ersetzt wirkenden Menü-Instanzen oder mehreren
  Menüs auf demselben Panel wird kein automatischer Wechsel vorgenommen.
- Beim Auswählen eines Hintergrundbildes wird eine laufende Diashow nur nach
  Bestätigung beendet. Beim Entfernen des aktiven Bildes wird nach Bestätigung
  zu einem einfarbigen Hintergrund gewechselt.

## Tests

```sh
python3 -m unittest discover -s tests -q
```
