#!/bin/bash
# Run the game in the background on this Mac, starting at login and restarting
# if it stops. Safe to run again after updating the code.
set -euo pipefail

cd "$(dirname "$0")/.."
root="$PWD"
label="disney-guess"
plist="$HOME/Library/LaunchAgents/$label.plist"
python="${PYTHON:-python3}"

"$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || {
  echo "Python 3.10 or newer is needed. Try: brew install python, then run this again." >&2
  exit 1
}

[ -d .venv ] || "$python" -m venv .venv
.venv/bin/pip install -q -r requirements.txt

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
rm -f "$plist"
plutil -create xml1 "$plist"
plutil -insert Label -string "$label" "$plist"
plutil -insert WorkingDirectory -string "$root" "$plist"
# One worker, because rooms live in its memory. Each player holds a thread.
plutil -insert ProgramArguments -json '["-w", "1", "--threads", "100", "-b", "127.0.0.1:5050", "app:app"]' "$plist"
plutil -insert ProgramArguments.0 -string "$root/.venv/bin/gunicorn" "$plist"
plutil -insert RunAtLoad -bool true "$plist"
plutil -insert KeepAlive -bool true "$plist"
plutil -insert StandardOutPath -string "$HOME/Library/Logs/$label.log" "$plist"
plutil -insert StandardErrorPath -string "$HOME/Library/Logs/$label.log" "$plist"

[ -n "${DRY_RUN:-}" ] && exit 0

launchctl bootout "gui/$UID/$label" 2>/dev/null && sleep 2
launchctl bootstrap "gui/$UID" "$plist"

for _ in $(seq 20); do
  if curl -fs -o /dev/null http://127.0.0.1:5050/; then
    echo "Running at http://localhost:5050"
    exit 0
  fi
  sleep 0.5
done
echo "It didn't start. See $HOME/Library/Logs/$label.log" >&2
exit 1
