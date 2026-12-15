#!/bin/bash
# Kursauswahl und Ordnernamen ändern.
APP="${MOODLESYNC_HOME:-$HOME/.moodlesync}"
[ -x "$APP/bin/moodlesync" ] || { echo "Noch nicht installiert – erst 'Installieren.command' doppelklicken."; read -n1 -s -r; exit 1; }
"$APP/bin/moodlesync" kurse
echo; read -n1 -s -r -p "Taste drücken zum Schließen …"; echo
