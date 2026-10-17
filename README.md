# Folder Raider

Holt automatisch Dateien von Windows-PCs im Netzwerk (oder aus lokalen Ordnern) ab und **verschiebt** sie in einen zentralen Zielordner – z. B. Scans vom Scanner-PC direkt ins Archiv.

Moderne Oberfläche im Windows-11-Stil (Fluent Design, Hell/Dunkel), gebaut mit PySide6 und [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets).

## Funktionen

- **Übersicht** mit Clients online, wartenden Dateien, heute verschobenen Dateien und Zielordner
- **Clients** mit einem oder mehreren Quellordnern (UNC `\\PC\Freigabe\Ordner` oder lokaler Pfad), einzeln aktivierbar
- **Status je Client**: Ping, SMB-Erreichbarkeit, freier Speicher, wartende Dateien
- **Automatik**: Übertragung im einstellbaren Intervall, zusätzlich „Jetzt ausführen“
- **Sicheres Verschieben**: erst kopieren (`.fr-part`), Größe prüfen, dann Quelle löschen; gesperrte Dateien werden im nächsten Lauf erneut versucht
- **Namenskonflikte**: vorhandene Dateien werden nie überschrieben, sondern umbenannt – `Datei (1).pdf`
- **Mindestalter**: Dateien, die gerade noch geschrieben werden, werden übersprungen
- Optional: Unterordner pro Client im Ziel, Unterordner der Quelle einbeziehen
- **Verlauf** aller Aktionen und Log-Datei
- **Optionales Logo** unter Einstellungen > Darstellung: PNG, JPG, BMP oder ICO auswählen.
  Es erscheint sofort im Fenstertitel und als Taskleisten-Symbol und bleibt nach einem Neustart erhalten.
  Mit „Entfernen“ wird wieder das Standard-Ordnersymbol verwendet; ein eigenes Logo ist nicht erforderlich.

## Starten

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

Tests:

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -t .
```

## Konfiguration & Logs

- Einstellungen: `%APPDATA%\Tackis Folder Raider\settings.json` (eine alte `clients.json` wird automatisch übernommen)
- Logs: `%APPDATA%\Tackis Folder Raider\logs\folder_raider.log`

Der bisherige Datenordner „Tackis Folder Raider“ bleibt aus Kompatibilitätsgründen bestehen.
Ein ausgewähltes Logo wird dort als `logo.png` gespeichert; die ursprüngliche Bilddatei wird
danach nicht mehr benötigt.

## EXE bauen

```powershell
.\.venv\Scripts\pip install pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name FolderRaider --collect-data qfluentwidgets main.py
```

Die GitHub Action `.github/workflows/build.yml` führt die Tests aus und baut die EXE bei jedem Push auf `main` (Artefakt `FolderRaider-EXE`).

## Projektstruktur

```
main.py                  Einstiegspunkt
folder_raider/core.py    Logik (Konfiguration, Netzwerk, Verschieben) – ohne Qt, getestet
folder_raider/app.py     Fluent-Oberfläche
tests/test_core.py       Unit-Tests
```