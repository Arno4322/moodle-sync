# MoodleSync

**Lädt das Material deiner Moodle-Kurse automatisch herunter und sortiert es in Ordner ein.**
Du wählst einmal deine Kurse aus, danach landen neue Folien, Übungsblätter und Lösungen von selbst in deinem Uni-Ordner – mehrmals täglich, ohne Klicken.

> 🇬🇧 *Automatically downloads your Moodle course files and sorts them into folders (lecture / exercise / in-class / other). Works even when your university has disabled the official Moodle web services, including SSO/Shibboleth logins. German UI; contributions welcome.*

```
Uni/
├── Analysis/
│   ├── Vorlesung/      Folien, Skript, Kapitel …
│   ├── Übung/          Übungsblätter, Lösungen, Hausaufgaben …
│   ├── Präsenz/        Präsenzübungen
│   ├── Sonstiges/      alles, was sich nicht eindeutig zuordnen lässt
│   └── Moodle-Links.md externe Links aus dem Kurs (Videos, Tools …)
└── Datenbanksysteme/
    └── …
```

## Was MoodleSync kann

- **Du suchst deine Kurse selbst aus.** Bei der Einrichtung loggst du dich ein, siehst deine Kurse aus dem aktuellen Semester und wählst per Nummer aus. Jeder Kurs bekommt einen Ordnernamen deiner Wahl.
- **Sortiert automatisch** in `Vorlesung`, `Übung`, `Präsenz` und `Sonstiges`, anhand von Dateiname, Aktivitätsname, Moodle-Ordner und Abschnitt. Stichwörter und Ordner sind frei konfigurierbar.
- **Funktioniert ohne Moodle-API:** Viele Unis haben die Webservices bzw. den App-Zugang abgeschaltet. MoodleSync nutzt eine normale Browser-Sitzung, so wie du selbst – auch mit SSO/Shibboleth.
- **Lädt nur Neues.** Dateien, die du schon hast (auch selbst heruntergeladen oder umbenannt), erkennt es am Inhalt.
- **Überschreibt nie deine Notizen.** Lädt ein Dozent eine neue Version hoch, wird deine Kopie nur ersetzt, wenn du sie nicht verändert hast. Sonst kommt die neue als `Datei (aktualisiert JJJJ-MM-TT).pdf` daneben.
- **Holt auch versteckte Fundstellen:** Dateien in Moodle-Ordnern, Übungsblätter als Anhang von Abgabe-Aufgaben (deine eigenen Abgaben nicht), PDFs in Textfeldern und auf Wunsch PDFs von externen Seiten (z. B. der Homepage einer Vorlesung).
- **Läuft automatisch** (Standard: 8, 13 und 19 Uhr) und meldet neue Dateien per Mitteilung.
- **Automatischer Login (optional):** Dein Passwort liegt im Schlüsselbund deines Systems, nie in einer Datei. Ist eine Anmeldung nötig, die das Skript nicht selbst kann (z. B. Zwei-Faktor), öffnet sich ein Login-Fenster.

## Installation

Voraussetzung: **Python 3.9 oder neuer.**

### macOS
1. Repo herunterladen (grüner Button **Code → Download ZIP**) und entpacken, oder `git clone`.
2. Im Ordner `macos` auf **`Installieren.command`** doppelklicken.
   Falls macOS die Datei blockiert: Rechtsklick → **Öffnen** → **Öffnen**.
3. Die Einrichtung startet automatisch (siehe unten).

Danach findest du im Ordner `macos` auch **Jetzt synchronisieren**, **Neu einloggen**, **Kurse ändern** und **Deinstallieren** zum Doppelklicken.

> Liegt dein Uni-Ordner auf dem Schreibtisch oder in Dokumente, fragt macOS beim ersten automatischen Lauf, ob „Python“ darauf zugreifen darf → **Erlauben**.

### Linux
```bash
git clone https://github.com/<dein-github-name>/moodle-sync.git
cd moodle-sync
bash install.sh
```
Benötigt `python3-venv`. Der Zeitplan wird als `crontab`-Eintrag angelegt.

### Windows (experimentell)
```powershell
git clone https://github.com/<dein-github-name>/moodle-sync.git
cd moodle-sync
py -m venv $HOME\.moodlesync\venv
$HOME\.moodlesync\venv\Scripts\pip install -r requirements.txt
$HOME\.moodlesync\venv\Scripts\python -m playwright install chromium
$HOME\.moodlesync\venv\Scripts\python moodlesync.py setup
```
Der Zeitplan wird über die Aufgabenplanung angelegt. Unter Windows ist MoodleSync bisher wenig getestet – Rückmeldungen sind willkommen!

## Einrichtung

Die Einrichtung (`moodlesync setup`) fragt nacheinander:

1. **Deine Moodle-Instanz** – z. B. *LMU München*, oder eine beliebige andere Moodle-Adresse.
2. **Zielordner** für deine Kurse (Standard: `~/Uni`).
3. **Automatischer Login** (optional): Benutzername und Passwort, gespeichert im System-Schlüsselbund.
4. **Login:** Es öffnet sich ein Browserfenster. Logg dich dort ganz normal ein (auch per Uni-SSO). Das Fenster schließt sich danach von selbst.
5. **Kursauswahl:** Du siehst deine Kurse aus dem aktuellen Semester und wählst per Nummer aus, z. B. `1,3,5-7`. Mit `a` werden auch Kurse aus früheren Semestern angezeigt.
6. **Ordnernamen:** Für jeden Kurs wird ein Name vorgeschlagen (z. B. „Analysis“ statt „Analysis (Informatik+Statistik) (WiSe 2026/27) (Prof. X)“). Enter übernimmt den Vorschlag. Liegt im Zielordner schon ein passender Ordner, gib einfach dessen Namen ein.
7. Optional eine **externe Webseite** pro Kurs, deren PDFs mitgeladen werden.
8. **Zeitplan** einschalten und **erste Synchronisation**.

## Befehle

Nach der Installation liegt der Startbefehl unter `~/.moodlesync/bin/moodlesync`. Tipp: Den Ordner `~/.moodlesync/bin` zu deinem `PATH` hinzufügen, dann reicht `moodlesync`.

| Befehl | Was passiert |
|---|---|
| `moodlesync` | synchronisieren |
| `moodlesync setup` | Einrichtung (erneut) durchlaufen |
| `moodlesync kurse` | Kursauswahl und Ordnernamen ändern |
| `moodlesync liste` | alle Kurse anzeigen, in denen du eingeschrieben bist |
| `moodlesync test` | Probelauf: zeigt, was wohin käme, lädt nichts herunter |
| `moodlesync login` | Login-Fenster öffnen (z. B. nach Passwortänderung) |
| `moodlesync sync --voll` | alles neu prüfen statt nur neue Einträge |
| `moodlesync zeitplan an` / `aus` | automatische Synchronisation ein-/ausschalten |

## Konfiguration

Alle Einstellungen stehen in `~/.moodlesync/config.json` (Beispiel: [`config.example.json`](config.example.json)).

| Schlüssel | Bedeutung |
|---|---|
| `ziel_ordner` | Wohin die Kursordner kommen |
| `kurse` | Deine Kurse: Moodle-ID, Ordnername, optionale `externe_seiten` |
| `kategorien` | Unterordner und ihre Stichwörter (reguläre Ausdrücke). **Reihenfolge = Priorität:** Passen mehrere, gewinnt die erste, z. B. „praesenz03loesung.pdf“ → Präsenz statt Übung |
| `standard_ordner` | Ordner, wenn kein Stichwort passt (Standard: `Sonstiges`) |
| `zeitplan_uhrzeiten` | z. B. `["08:00", "13:00", "19:00"]` – danach `moodlesync zeitplan an` |
| `pause_sekunden` | Pause zwischen Anfragen, um den Server zu schonen |
| `benachrichtigungen` | Mitteilungen bei neuen Dateien (macOS, Linux mit `notify-send`) |

**So wird einsortiert:** Geprüft wird vom Spezifischsten zum Allgemeinsten – Dateiname → Name der Aktivität → Moodle-Ordner → Abschnitt → Kursname. Der erste Text, in dem ein Stichwort vorkommt, entscheidet.

## Deine Uni fehlt?

MoodleSync funktioniert mit jedem Moodle ab Version 4.0. Wähle in der Einrichtung „Andere Moodle-Instanz“ und gib die Adresse ein. Meldest du dich per SSO an, gib als Login-Adresse die URL an, auf die der Login-Knopf deiner Uni führt.

Läuft es bei deiner Uni? Ergänze sie gern in `PRESETS` in `moodlesync.py` und schick einen Pull Request.

## Sicherheit & Datenschutz

- MoodleSync läuft komplett lokal auf deinem Rechner und sendet nichts an Dritte.
- Dein Passwort (falls hinterlegt) liegt nur im Schlüsselbund deines Systems (macOS-Schlüsselbund, Windows-Anmeldeinformationen, Linux Secret Service).
- Die Login-Sitzung liegt in `~/.moodlesync/session.json` und ist nur für dich lesbar. **Gib diese Datei nie weiter.**
- MoodleSync lädt nur Kurse, in denen du selbst eingeschrieben bist, und macht Pausen zwischen den Anfragen. Beachte trotzdem die Nutzungsbedingungen deiner Hochschule.

## Fehlerbehebung

| Problem | Lösung |
|---|---|
| Mitteilung „Login nötig“ | `moodlesync login` bzw. **Neu einloggen.command** |
| Login-Fenster nicht zu sehen | Es heißt „Chrome for Testing“ / „Chromium“ und liegt evtl. hinter anderen Fenstern (⌘+Tab) |
| „Kein Schreibzugriff“ (macOS) | Systemeinstellungen → Datenschutz & Sicherheit → Dateien und Ordner → Python erlauben |
| Datei landet im falschen Unterordner | Stichwörter unter `kategorien` in der config anpassen |
| Kurs fehlt in der Auswahl | `moodlesync kurse`, dann `a` für Kurse aus früheren Semestern |
| Was ist passiert? | Protokoll der automatischen Läufe: `~/.moodlesync/sync.log` |

## Entwicklung

Die Tests laufen gegen einen nachgebauten Moodle-Server, ein echtes Moodle ist nicht nötig:

```bash
pip install -r requirements.txt pytest
python -m playwright install chromium
pytest -q
```

Bei jedem Push laufen sie automatisch über GitHub Actions.

## Lizenz & Haftungsausschluss

[MIT](LICENSE). MoodleSync ist ein inoffizielles Projekt und steht in keiner Verbindung zu Moodle Pty Ltd oder einer Hochschule. Nutzung auf eigene Verantwortung.
