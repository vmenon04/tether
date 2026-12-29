#!/usr/bin/env bash
# Builds Tether.app.  Usage: macapp/build.sh <output folder>
#
# SIGN_IDENTITY names the certificate to sign with. Without one the signature is ad hoc:
# fine for development, but macOS then takes every build for a different app.
set -euo pipefail
out="$(mkdir -p "$1" && cd "$1" && pwd)"
cd "$(dirname "$0")"

version="$(sed -n 's/^version = "\(.*\)"$/\1/p' ../pyproject.toml)"
swift build -c release --product Tether
app="$out/Tether.app"
rm -rf "${out:?}/Tether.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$(swift build -c release --show-bin-path)/Tether" "$app/Contents/MacOS/Tether"
cp AppIcon.icns "$app/Contents/Resources/"
sed "s/VERSION/$version/" Info.plist >"$app/Contents/Info.plist"
plutil -lint -s "$app/Contents/Info.plist"
codesign --force --sign "${SIGN_IDENTITY:--}" "$app"
codesign --verify --strict "$app"
echo "$app"
