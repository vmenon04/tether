#!/usr/bin/env bash
# Updates a fresh install to made-up later versions, two of them broken. Used by CI, after
# scripts/check_mac_install.sh. Never run it on an install you use: it ends by deleting it.
#
#   scripts/check_mac_update.sh <folder made by build_mac_release.sh>
set -euo pipefail

dist="$(cd "$1" && pwd)"
root="$HOME/Library/Application Support/tether"
mac="$HOME/.local/bin/tether-mac"
work="$(mktemp -d)"
git clone -q . "$work/repo"
cd "$work/repo"
git config user.name ci
git config user.email ci@example.invalid

release() { # <version>: commits what is there and builds it as that version
    sed -i '' "s/^version = \".*\"\$/version = \"$1\"/" pyproject.toml
    git add -A
    git commit -qm "$1"
    rm -rf "${work:?}/Tether.app"
    cp -R "$dist/Tether.app" "$work/Tether.app"
    plutil -replace CFBundleShortVersionString -string "$1" "$work/Tether.app/Contents/Info.plist"
    codesign --force --sign - "$work/Tether.app" 2>/dev/null
    scripts/build_mac_release.sh HEAD "$work/$1" "$work/Tether.app" >/dev/null
}
install() { # <folder> [options]
    local folder="$1"
    shift
    bash -s -- --yes --from "$(ls "$folder"/tether-*.tar.gz)" "$@" <"$folder/install_mac.sh"
}
migration() { # <revision> <the one before> <SQL>
    printf 'from alembic import op\nrevision = "%s"\ndown_revision = "%s"\ndef upgrade():\n    op.execute("%s")\n' \
        "$1" "$2" "$3" >"alembic/versions/$1_check.py"
}
sql() {
    local password
    password="$(sed -n 's/^POSTGRES_PASSWORD=//p' "$root/tether.env")"
    PGPASSWORD="$password" /opt/homebrew/opt/postgresql@16/bin/psql \
        -h "$root/run" -U tether -d tether -Atc "$1"
}
app_version() {
    codesign --verify --strict "$HOME/Applications/Tether.app"
    plutil -extract CFBundleShortVersionString raw "$HOME/Applications/Tether.app/Contents/Info.plist"
}
version() { curl -sf http://localhost:8000/api/today | sed 's/.*"version":"\([^"]*\)".*/\1/'; }
schema() { sql "SELECT string_agg(relname || relkind::text, ',' ORDER BY relname) FROM pg_class WHERE relnamespace = 'public'::regnamespace"; }

install "$dist"
head="$(sql "SELECT version_num FROM alembic_version")"
sql "CREATE TABLE kept (v int); INSERT INTO kept VALUES (42)" >/dev/null

migration 9001 "$head" "CREATE TABLE added (v int)"
release 99.0.0
install "$work/99.0.0"
[ "$(version)" = 99.0.0 ]
[ "$(app_version)" = 99.0.0 ]
[ "$(sql "SELECT count(*) FROM added")" = 0 ]
[ "$(sql "SELECT v FROM kept")" = 42 ]
[ -s "$root/backups/before-99.0.0.dump" ]
echo "ok: an update migrates and keeps the data"

before="$(schema)"
migration 9002 9001 "DROP TABLE kept"
migration 9003 9002 "SELECT 1 / 0"
release 99.0.1
if install "$work/99.0.1"; then exit 1; fi
[ "$(version)" = 99.0.0 ]
[ "$(sql "SELECT v FROM kept")" = 42 ]
[ "$(sql "SELECT version_num FROM alembic_version")" = 9001 ]
[ "$(schema)" = "$before" ]
echo "ok: a failed migration goes back to the old version and its data"

rm alembic/versions/9003_check.py
echo 'raise RuntimeError("broken on purpose")' >>src/tether/api/app.py
release 99.0.2
if install "$work/99.0.2"; then exit 1; fi
[ "$(version)" = 99.0.0 ]
[ "$(sql "SELECT v FROM kept")" = 42 ]
[ "$(schema)" = "$before" ]
[ "$(app_version)" = 99.0.0 ]
[ "$("$mac" status | grep -c ': running$')" = 4 ]
curl -sf 'http://localhost:3001/grafana/api/ds/query' -H 'content-type: application/json' -d '{
    "from": "now-1h", "to": "now", "queries": [{"refId": "A", "rawQuery": true,
    "format": "table", "datasource": {"type": "postgres", "uid": "tether-pg"},
    "rawSql": "SELECT count(*) FROM app_config"}]}' | grep -q '"values":\[\[1\]\]'
echo "ok: a version that doesn't start goes back too, with its migrations undone"

if install "$dist" 2>"$work/error"; then exit 1; fi
grep -q "which is newer than" "$work/error"
[ "$(version)" = 99.0.0 ]
echo "ok: an older version is refused"
echo delete | "$mac" uninstall --delete-data
