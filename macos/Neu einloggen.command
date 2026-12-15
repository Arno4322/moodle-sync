#!/bin/bash
# Login-Fenster öffnen (z. B. wenn eine Mitteilung „Login nötig“ kam) und danach synchronisieren.
APP="${MOODLESYNC_HOME:-$HOME/.moodlesync}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
[ -x "$APP/bin/moodlesync" ] || { echo "Noch nicht installiert – erst 'Installieren.command' doppelklicken."; read -n1 -s -r; exit 1; }
if [ "$REPO/moodlesync.py" -nt "$APP/moodlesync.py" ]; then cp "$REPO/moodlesync.py" "$APP/moodlesync.py" && echo "✓ Neue Version übernommen"; fi
"$APP/bin/moodlesync" login
echo; read -n1 -s -r -p "Taste drücken zum Schließen …"; echo
