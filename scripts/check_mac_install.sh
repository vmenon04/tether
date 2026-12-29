#!/usr/bin/env bash
# Repairs, uninstalls and reinstalls Tether, after scripts/check_mac_services.sh. Used by CI.
# Never run it on an install you use: it deletes the data.
#
#   scripts/check_mac_install.sh <folder made by build_mac_release.sh>
set -euo pipefail

dist="$1"
root="$HOME/Library/Application Support/tether"
mac="$HOME/.local/bin/tether-mac"
archive="$(ls "$dist"/tether-*.tar.gz)"
install() { bash -s -- --yes --from "$archive" <"$dist/install_mac.sh"; }
number() { # <SQL>, through the app's own settings
    (
        set -a
        # shellcheck disable=SC1091
        . "$root/tether.env"
        PGPASSWORD="$POSTGRES_PASSWORD" /opt/homebrew/opt/postgresql@16/bin/psql \
            -h "$root/run" -U tether -d tether -Atc "$1"
    )
}

grep -q '^HR_MAX_ESTIMATE=180$' "$root/tether.env" # 208 - 0.7 x 40
[ "$(stat -f %Lp "$root/tether.env")" = 600 ]
"$root/current/.venv/bin/python" -c 'import bleak'
"$root/current/.venv/bin/python" "$root/current/scripts/auto_drain.py" --status | grep -q never

app="$HOME/Applications/Tether.app"
codesign --verify --strict "$app"
pgrep -qf "$app/Contents/MacOS/Tether"
echo "ok: the app is installed, intact and running"

install
number "CREATE TABLE kept (v int); INSERT INTO kept VALUES (42)" >/dev/null
rm "$root/current" "$root/releases"/*/.unpacked
passwords="$(grep PASSWORD "$root/tether.env")"
install
[ "$(number "SELECT v FROM kept")" = 42 ]
[ "$(grep PASSWORD "$root/tether.env")" = "$passwords" ]
echo "ok: installing again repairs, and keeps the data and passwords"

touch "$root/captures/a-recording"
"$mac" uninstall --keep-data
[ ! -e "$app" ] && [ ! -e "$mac" ] && [ ! -e "$root/current" ] && [ ! -e "$root/releases" ]
if ls "$HOME"/Library/LaunchAgents/local.tether.* 2>/dev/null; then exit 1; fi
if launchctl list | grep local.tether; then exit 1; fi
[ -e "$root/captures/a-recording" ]
install
[ "$(number "SELECT v FROM kept")" = 42 ]
echo "ok: uninstalling can keep the data, and a later install finds it"

if echo no | "$mac" uninstall --delete-data; then exit 1; fi
[ -e "$root/captures/a-recording" ]
echo delete | "$mac" uninstall --delete-data
[ ! -e "$root" ] && [ ! -e "$HOME/Library/Logs/tether" ] && [ ! -e "$mac" ]
if pgrep -fl "Application Support/tether|Tether.app"; then exit 1; fi
echo "ok: deleting needs the word, and leaves nothing"

good="$archive"
mkdir -p "$dist/damaged"
archive="$dist/damaged/$(basename "$good")"
{ cat "$good" && printf 'x'; } >"$archive"
if install 2>"$dist/error"; then exit 1; fi
grep -q "did not match its checksum" "$dist/error"
[ ! -e "$root/current" ]
echo "ok: a damaged download is refused"
