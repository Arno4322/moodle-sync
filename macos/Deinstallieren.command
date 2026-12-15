#!/bin/bash
# Entfernt Zeitplan und Programm. Deine heruntergeladenen Kursdateien bleiben erhalten.
APP="${MOODLESYNC_HOME:-$HOME/.moodlesync}"
read -r -p "MoodleSync wirklich entfernen? Deine Kursdateien bleiben erhalten. [j/N] " A
[ "$A" = "j" ] || exit 0
[ -x "$APP/bin/moodlesync" ] && "$APP/bin/moodlesync" zeitplan aus
rm -rf "$APP"
echo "✓ MoodleSync entfernt. (Ein evtl. gespeichertes Passwort findest du in der Schlüsselbundverwaltung unter „moodlesync“.)"
read -n1 -s -r -p "Taste drücken zum Schließen …"; echo
