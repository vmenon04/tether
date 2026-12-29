#!/usr/bin/env bash
# Builds what a Mac install downloads: tether-<version>.tar.gz from a commit, and the
# installer with that version and the archive's checksum filled in. The app, from
# macapp/build.sh, goes in the archive too, so it always has the server's version.
#
#   scripts/build_mac_release.sh <commit or tag> <output folder> [Tether.app]
set -euo pipefail
cd "$(dirname "$0")/.."

ref="$1"
out="$2"
app="${3:-}"
version="$(git show "$ref:pyproject.toml" | sed -n 's/^version = "\(.*\)"$/\1/p')"
mkdir -p "$out"
archive="$out/tether-$version.tar.gz"
work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT
git archive --prefix="tether-$version/" "$ref" \
    src alembic alembic.ini grafana scripts pyproject.toml uv.lock README.md LICENSE |
    tar -x -C "$work"
[ -z "$app" ] || cp -R "$app" "$work/tether-$version/Tether.app"
# No Mac-only extra files in the archive: they would break the app's signature.
COPYFILE_DISABLE=1 tar -czf "$archive" -C "$work" "tether-$version"
sha256="$(shasum -a 256 "$archive" | cut -d' ' -f1)"
git show "$ref:scripts/install_mac.sh" |
    sed -e "s/^version=\"\"\$/version=\"$version\"/" -e "s/^sha256=\"\"\$/sha256=\"$sha256\"/" \
        >"$out/install_mac.sh"
grep -qx "version=\"$version\"" "$out/install_mac.sh"
grep -qx "sha256=\"$sha256\"" "$out/install_mac.sh"
echo "$archive"
