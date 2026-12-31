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

# The recovery words are in the keychain. The next version must still read them, without a
# question, and another program must not.
cat >"$work/words.swift" <<'SWIFT'
import Foundation
import Security
SecKeychainSetUserInteractionAllowed(false)
var item: [String: Any] = [
    kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "local.tether.check",
]
var status = errSecSuccess
switch CommandLine.arguments[1] {
case "save":
    item[kSecValueData as String] = Data("words".utf8)
    status = SecItemAdd(item as CFDictionary, nil)
case "read":
    var found: CFTypeRef?
    item[kSecReturnData as String] = true
    status = SecItemCopyMatching(item as CFDictionary, &found)
default: status = SecItemDelete(item as CFDictionary)
}
print("BUILD", CommandLine.arguments[1], status)
exit(status == errSecSuccess ? 0 : 1)
SWIFT
for build in 1 2 other; do
    sed "s/BUILD/$build/" "$work/words.swift" >"$work/words-$build.swift"
    swiftc -suppress-warnings "$work/words-$build.swift" -o "$work/words-$build"
done
codesign --force --identifier local.tether.app --sign "$SIGN_IDENTITY" "$work/words-1" "$work/words-2"
"$work/words-1" save
"$work/words-2" read
if "$work/words-other" read; then exit 1; fi
"$work/words-1" delete
echo "ok: an update still reads the recovery words, and another program can't"
