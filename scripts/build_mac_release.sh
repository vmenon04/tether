#!/usr/bin/env bash
# Builds what a Mac install downloads: tether-<version>.tar.gz from a commit, and the
# installer with that version and the archive's checksum filled in.
#
#   scripts/build_mac_release.sh <commit or tag> <output folder>
set -euo pipefail
cd "$(dirname "$0")/.."

ref="$1"
out="$2"
version="$(git show "$ref:pyproject.toml" | sed -n 's/^version = "\(.*\)"$/\1/p')"
mkdir -p "$out"
archive="$out/tether-$version.tar.gz"
git archive --format=tar.gz --prefix="tether-$version/" -o "$archive" "$ref" \
    src alembic alembic.ini grafana scripts pyproject.toml uv.lock README.md LICENSE
sha256="$(shasum -a 256 "$archive" | cut -d' ' -f1)"
git show "$ref:scripts/install_mac.sh" |
    sed -e "s/^version=\"\"\$/version=\"$version\"/" -e "s/^sha256=\"\"\$/sha256=\"$sha256\"/" \
        >"$out/install_mac.sh"
grep -qx "version=\"$version\"" "$out/install_mac.sh"
grep -qx "sha256=\"$sha256\"" "$out/install_mac.sh"
echo "$archive"
