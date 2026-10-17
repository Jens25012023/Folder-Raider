# Folder Raider

Holt automatisch Dateien von Windows-PCs im Netzwerk (oder aus lokalen Ordnern) ab und **verschiebt** sie in einen zentralen Zielordner – z. B. Scans vom Scanner-PC direkt ins Archiv.

Moderne Oberfläche im Windows-11-Stil (Fluent Design, Hell/Dunkel), gebaut mit PySide6 und [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets).

## Funktionen

- **Übersicht** mit Clients online, wartenden Dateien, heute verschobenen Dateien und Zielordner
- **Clients** mit einem oder mehreren Quellordnern (UNC `\\PC\Freigabe\Ordner` oder lokaler Pfad), einzeln aktivierbar
- **Status je Client**: Ping, SMB-Erreichbarkeit, freier Speicher, wartende Dateien
- **Automatik**: Übertragung im einstellbaren Intervall, zusätzlich „Jetzt ausführen“
- **Tray**: Beim Schließen optional im Infobereich weiterlaufen; Menü mit Öffnen, Ausführen und Beenden.
- **Windows-Autostart**: Optional nach der Benutzeranmeldung im Hintergrund starten.
- **Benachrichtigungen**: Eine Windows-Meldung pro Lauf bei verschobenen Dateien oder Fehlern, abschaltbar.
- **Dateifilter je Client**: z. B. `*.pdf; *.jpg` (leer = alle Dateien, Groß-/Kleinschreibung egal).
- **Optionaler Windows-Dienst**: Übertragungen auch ohne angemeldeten Benutzer.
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

## Hintergrundbetrieb auf dem Desktop

Unter **Einstellungen > Hintergrundbetrieb**:

- **Beim Schließen im Tray weiterlaufen** (standardmäßig ein): Das X blendet das Fenster aus,
  die Automatik läuft weiter. Über das Tray-Symbol kannst du das Fenster wieder öffnen,
  einen Lauf starten oder die App vollständig beenden. Ohne verfügbaren Tray beendet das X die App.
- **Mit Windows starten** (standardmäßig aus): Setzt nur für das aktuelle Konto einen Eintrag
  `Folder Raider` unter `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
  Beim Start wird `--background` verwendet. Ohne Tray öffnet sich das Fenster stattdessen normal.
  Nach dem Verschieben der EXE den Autostart aus- und wieder einschalten.
- **Windows-Benachrichtigungen** (standardmäßig ein): Meldet die Anzahl verschobener Dateien und
  Fehler am Ende eines Laufs. Leere Läufe erzeugen keine Meldung. Windows kann Meldungen durch
  seine Benachrichtigungseinstellungen bzw. „Nicht stören“ unterdrücken.

Beim Start aus dem Quellcode nutzt der Autostart den absoluten Pfad zur virtuellen Umgebung
(`pythonw.exe`) und zu `main.py`. Diese Dateien müssen an ihrem Platz bleiben.
Pro Benutzerprofil wird nur eine Desktop-Instanz gestartet.

## Dateifilter

Im Dialog **Client hinzufügen/bearbeiten > Dateifilter** mehrere Muster mit Semikolon trennen:
`*.pdf; *.jpg; Scan_??.png`. `*` steht für beliebig viele Zeichen, `?` für genau ein Zeichen.
Die Muster gelten für Dateinamen, nicht für Pfade, auch beim Einbeziehen von Unterordnern.
Ein leeres Feld übernimmt wie bisher alle Dateien. Die Anzeige „Wartende Dateien“ nutzt dieselben Filter.
Interne temporäre Dateien werden unabhängig vom Filter nie übernommen.

## Optionaler Windows-Dienst

Der Dienst ist ein **separates Programm ohne Oberfläche**. Seine Installation ist optional
und erfordert Administratorrechte; die Desktop-App installiert ihn nicht selbst.

### Konfiguration vorbereiten

1. Ziel, Clients, Filter und Intervall in der Desktop-App einstellen und **Automatisch verschieben**
   einschalten. Für Freigaben UNC-Pfade statt gemappter Laufwerke verwenden.
2. Unter **Einstellungen > Hintergrundbetrieb > Optionaler Windows-Dienst > Exportieren**
   die Konfiguration in einen Ordner exportieren.
3. Als Administrator die exportierte `settings.json` nach
   `%PROGRAMDATA%\Folder Raider\settings.json` kopieren (Ordner gegebenenfalls erstellen).
   Der Dienst verwendet niemals automatisch die persönlichen APPDATA-Einstellungen.
4. Nur Administratoren und das Dienstkonto dürfen diese Dienstkonfiguration verändern.
   Dem Dienstkonto Lesezugriff auf die Konfiguration und Schreibzugriff auf den Unterordner `logs`
   gewähren. Zugangsdaten gehören nicht in die JSON-Datei.

Änderungen an Desktop-Einstellungen werden **nicht automatisch** zum Dienst übertragen.
Nach Änderungen erneut exportieren und die Dienstkonfiguration ersetzen; der Dienst liest
sie spätestens beim nächsten Prüfzyklus (normalerweise alle 2 Sekunden) erneut ein.
Bei einer Änderung beginnt ein neuer Lauf; bei laufenden Übertragungen erst nach deren Abschluss.
Mit `auto_run: false` pausiert er. Fehlende oder beschädigte Konfigurationen werden protokolliert
und nicht mit Standardwerten oder einer älteren Konfiguration ausgeführt.

### Installieren und betreiben

Den **gesamten** gebauten Ordner `FolderRaiderService` einschließlich `_internal` an einen
dauerhaften, durch Administratoren geschützten Ort kopieren, z. B. unter `C:\Program Files`.
Dann in einer **PowerShell als Administrator**, im Programmordner:

```powershell
.\FolderRaiderService.exe --startup manual install
```

Vor dem ersten Start in `services.msc` beim Dienst **Folder Raider** unter **Anmelden**
ein geeignetes Dienstkonto einstellen. Es benötigt „Anmelden als Dienst“ sowie Lese- und
Löschrechte an allen Quellen und Schreibrechte am Ziel (Freigabe- **und** NTFS-Rechte).
Das bei der Installation voreingestellte LocalSystem-Konto hat nicht die Netzwerkrechte
deines angemeldeten Benutzers. Kennwörter nicht in Skripten oder Befehlszeilen hinterlegen.

Anschließend:

```powershell
sc.exe config FolderRaider start= delayed-auto
.\FolderRaiderService.exe start
.\FolderRaiderService.exe --wait 60 stop
.\FolderRaiderService.exe remove
```

Die letzten beiden Befehle dienen zum späteren Stoppen bzw. Deinstallieren.
Ein Stop beendet die Schleife zwischen Dateien; eine bereits laufende Datei wird erst sicher
abgeschlossen. Bei langsamen Netzwerkzugriffen kann das länger als 60 Sekunden dauern.

- Dienstprotokolle: `%PROGRAMDATA%\Folder Raider\logs\folder_raider.log`.
- Solange der Dienst läuft, pausiert die Desktop-App eigene Übertragungen. Ihre Übersicht
  zeigt weiterhin ihre persönlichen Clients; sie ist kein Live-Monitor des Dienstes.
- Eine zusätzliche globale Windows-Sperre verhindert gleichzeitige Dateiübertragungen durch
  mehrere Folder-Raider-Prozesse auf diesem PC. Sie ersetzt keine Koordination mehrerer PCs.
- Dienste können keine Tray-Symbole oder Windows-Meldungen im Benutzerdesktop anzeigen.
  Im Dienstbetrieb stehen dafür die Protokolle zur Verfügung.
- Deinstallation entfernt weder Konfiguration noch Protokolle.

## EXE bauen

```powershell
.\.venv\Scripts\pip install pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name FolderRaider --collect-data qfluentwidgets main.py
```

Optional zusätzlich den Dienst bauen:

```powershell
.\.venv\Scripts\pip install -r requirements-service.txt
.\.venv\Scripts\pyinstaller --noconfirm --onedir --console --name FolderRaiderService --hidden-import win32timezone folder_raider_service.py
```

Die GitHub Action `.github/workflows/build.yml` führt die Tests aus und baut Desktop-EXE und
Dienstordner bei jedem Push auf `main` (Artefakt `FolderRaider-EXE`).

## Projektstruktur

```
main.py                  Einstiegspunkt
folder_raider/core.py    Logik (Konfiguration, Netzwerk, Verschieben) – ohne Qt, getestet
folder_raider/app.py     Fluent-Oberfläche
folder_raider/background.py     Autostart und prozessübergreifende Windows-Sperren
folder_raider/service_runner.py Headless-Laufsteuerung
folder_raider/windows_service.py Windows-Dienstadapter (pywin32, optional)
folder_raider_service.py  Dienst-Einstiegspunkt
tests/test_core.py       Unit-Tests
tests/test_app.py        Oberflächen- und Tray-Tests
tests/test_background.py Autostart- und Sperrentests
tests/test_service.py    Tests des Dienstbetriebs
```