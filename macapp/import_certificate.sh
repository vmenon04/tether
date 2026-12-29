#!/usr/bin/env bash
# Puts the signing certificate in a keychain of its own on a CI machine, and prints the identity
# for build.sh's SIGN_IDENTITY. Reads MAC_CERTIFICATE (the .p12 in base64) and
# MAC_CERTIFICATE_PASSWORD.
set -euo pipefail
[ "${CI:-}" = true ] || { echo "Only for CI: it changes the list of keychains." >&2; exit 1; }
if [ -z "${MAC_CERTIFICATE:-}" ] || [ -z "${MAC_CERTIFICATE_PASSWORD:-}" ]; then
    echo "::error::The secrets MAC_CERTIFICATE and MAC_CERTIFICATE_PASSWORD are not set" >&2
    exit 1
fi
umask 077
work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT
keychain="$RUNNER_TEMP/signing.keychain-db"
password="$(uuidgen)"
base64 --decode <<<"$MAC_CERTIFICATE" >"$work/certificate.p12"
{
    security create-keychain -p "$password" "$keychain"
    security set-keychain-settings "$keychain" # no locking after a while
    security unlock-keychain -p "$password" "$keychain"
    security import "$work/certificate.p12" -k "$keychain" -P "$MAC_CERTIFICATE_PASSWORD" \
        -T /usr/bin/codesign
    # Without this, codesign waits for somebody to click "Allow".
    security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain"
    security list-keychains -d user -s "$keychain" login.keychain-db
} >/dev/null
identity="$(security find-identity -p codesigning "$keychain" | grep -oE '[0-9A-F]{40}' | head -n 1)"
[ -n "$identity" ]
echo "$identity"
