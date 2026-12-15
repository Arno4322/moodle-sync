#!/bin/bash
# MoodleSync installieren / aktualisieren – Doppelklick genügt.
cd "$(dirname "$0")/.." || exit 1
bash ./install.sh
echo; read -n1 -s -r -p "Taste drücken zum Schließen …"; echo
