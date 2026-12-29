#!/usr/bin/env bash
# Checks Tether's services on a Mac after scripts/install_mac.sh, then stops them. Used
# by CI. Don't run it on an install you use: it kills services to see them come back.
set -euo pipefail

root="$HOME/Library/Application Support/tether"
api=http://localhost:8000
grafana=http://localhost:3001/grafana
mac() { "$HOME/.local/bin/tether-mac" "$@"; }

until_ok() { # <seconds> <command...>
    local end=$((SECONDS + $1))
    shift
    until "$@" >/dev/null 2>&1; do
        if [ "$SECONDS" -ge "$end" ]; then
            echo "gave up on: $*" >&2
            mac status >&2
            return 1
        fi
        sleep 1
    done
}
running() { [ "$(mac status | grep -c ': running$')" = 4 ]; }
pid_of() { launchctl print "gui/$(id -u)/local.tether.$1" | awk '$1 == "pid" {print $3; exit}'; }
replaced() { # <service> <old pid>
    local now
    now=$(pid_of "$1")
    [ -n "$now" ] && [ "$now" != "$2" ]
}
query() {
    curl -sf "$grafana/api/ds/query" -H 'content-type: application/json' -d '{"from": "now-1h",
        "to": "now", "queries": [{"refId": "A", "rawQuery": true, "format": "table",
        "datasource": {"type": "postgres", "uid": "tether-pg"},
        "rawSql": "SELECT count(*) FROM app_config"}]}' | grep -q '"values":\[\[1\]\]'
}
dashboards() {
    [ "$(curl -sf "$grafana/api/search?type=dash-db" | grep -o '"uid":"band-' | wc -l)" -eq 3 ]
}

until_ok 120 curl -sf "$api/api/today"
until_ok 120 dashboards
until_ok 30 query
running
echo "ok: four services run; the api and Grafana read the database"

[ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "$api/")" = 400 ]
if lsof -nP -a -iTCP -sTCP:LISTEN -c postgres; then
    echo "Postgres listens on a network port" >&2
    exit 1
fi
if lsof -nP -iTCP -sTCP:LISTEN | grep -E ':(8000|3001) ' | grep -v '127\.0\.0\.1:'; then
    echo "a service accepts connections from other computers" >&2
    exit 1
fi
echo "ok: only this Mac can connect, and only by its own name"

for service in postgres api; do
    old=$(pid_of "$service")
    kill -9 "$old"
    until_ok 60 replaced "$service" "$old"
    sleep 3
    until_ok 90 curl -sf "$api/api/today"
    until_ok 30 running
    echo "ok: $service came back after being killed"
done

log="$HOME/Library/Logs/tether/api.log"
head -c 11000000 /dev/zero | tr '\0' x >>"$log"
mac trim-logs
curl -sf "$api/healthz" >/dev/null
until_ok 10 grep -q healthz "$log"
[ "$(stat -f %z "$log")" -lt 1000000 ]
echo "ok: a large log is emptied, and the running api still writes to it"

mac stop
[ "$(mac status | grep -c ': not loaded$')" = 4 ]
if pgrep -fl "$root/(postgres|current)"; then
    echo "still running after stop" >&2
    exit 1
fi
tail -n 1 "$HOME/Library/Logs/tether/postgres.log" | grep -q "database system is shut down"
echo "ok: everything stopped, Postgres cleanly"

mac start
until_ok 90 curl -sf "$api/api/today"
mac stop
echo "ok: started and stopped again"
