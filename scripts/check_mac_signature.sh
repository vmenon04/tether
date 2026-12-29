#!/usr/bin/env bash
# Two builds signed with one certificate must be the same app to macOS, or every update would
# lose the Bluetooth permission. Used by CI, with a certificate made for the occasion.
#
#   scripts/check_mac_signature.sh <new folder>
set -euo pipefail
mkdir "$1"
work="$(cd "$1" && pwd)"
cd "$(dirname "$0")/.."

macapp/make_certificate.sh "$work/certificate" >/dev/null
MAC_CERTIFICATE="$(base64 <"$work/certificate/tether-signing.p12")"
MAC_CERTIFICATE_PASSWORD="$(cat "$work/certificate/password")"
export MAC_CERTIFICATE MAC_CERTIFICATE_PASSWORD
SIGN_IDENTITY="$(macapp/import_certificate.sh)"
export SIGN_IDENTITY

requirement() { codesign -d -r- "$1" 2>/dev/null | sed -n 's/^designated => //p'; }
macapp/build.sh "$work/1" >/dev/null
cp macapp/Info.plist "$work/"
sed -i '' 's/VERSION/VERSION.1/' macapp/Info.plist # a different build
macapp/build.sh "$work/2" >/dev/null
cp "$work/Info.plist" macapp/Info.plist

first="$(requirement "$work/1/Tether.app")"
echo "$first"
grep -q 'identifier "local.tether.app" and certificate' <<<"$first"
[ "$(requirement "$work/2/Tether.app")" = "$first" ]
codesign --verify --strict -R="$first" "$work/2/Tether.app"
if cmp -s "$work/1/Tether.app/Contents/Info.plist" "$work/2/Tether.app/Contents/Info.plist"; then exit 1; fi
echo "ok: a new build signed with the same certificate is the same app"
