#!/usr/bin/env bash
# MoodleSync – Installation für macOS und Linux.
# Legt Programm + Python-Umgebung in ~/.moodlesync an und startet danach die Einrichtung.
# Erneut ausführen = Update (Einstellungen bleiben erhalten).
set -euo pipefail
cd "$(dirname "$0")"
SRC="$(pwd)"
APP="${MOODLESYNC_HOME:-$HOME/.moodlesync}"
VENV="$APP/venv"

fehler() { echo; echo "❌ $1"; exit 1; }

echo "=== MoodleSync installieren ==="
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -z "$PY" ] && fehler "Python 3.9 oder neuer nicht gefunden. macOS: 'xcode-select --install' oder 'brew install python'. Linux: Paket 'python3' + 'python3-venv'."
echo "✓ Python: $PY"

mkdir -p "$APP/bin"
cp "$SRC/moodlesync.py" "$APP/moodlesync.py"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV" || fehler "Python-Umgebung konnte nicht angelegt werden (Linux: Paket python3-venv installieren)."
echo "… installiere Abhängigkeiten (einmalig 1–2 Minuten)"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$SRC/requirements.txt" || fehler "pip install fehlgeschlagen."
"$VENV/bin/python" -m playwright install chromium || fehler "Chromium für Playwright konnte nicht installiert werden."

# Startbefehl: ~/.moodlesync/bin/moodlesync
cat > "$APP/bin/moodlesync" <<EOF
#!/usr/bin/env bash
exec "$VENV/bin/python" "$APP/moodlesync.py" "\$@"
EOF
chmod +x "$APP/bin/moodlesync"
echo "✓ Installiert in $APP"
echo "  Startbefehl: $APP/bin/moodlesync   (Tipp: Ordner $APP/bin zu deinem PATH hinzufügen)"
echo

if [ "${1:-}" != "--ohne-setup" ]; then
  if "$VENV/bin/python" -c "import json,sys; sys.exit(0 if json.load(open('$APP/config.json')).get('kurse') else 1)" 2>/dev/null; then
    echo "Bestehende Einrichtung gefunden – Update fertig. Kurse ändern: moodlesync kurse"
  else
    "$APP/bin/moodlesync" setup
  fi
fi
