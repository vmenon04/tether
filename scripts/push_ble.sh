#!/usr/bin/env bash
# Copy Bluetooth captures from this computer to the server that runs the stack. The worker
# there checks every few minutes and imports any capture that is new or has changed, however
# old; nothing else needs running. Not needed if the stack runs on this computer.
#
#   TETHER_HOST=myserver TETHER_CAPTURES=/path/to/captures ./scripts/push_ble.sh
#
# TETHER_HOST is an ssh destination. TETHER_CAPTURES is the server folder the worker mounts
# at /captures (CAPTURES_DIR in the server's .env; default tether/captures, relative to
# your home folder there). CAPTURES_DIR is this computer's folder, if not captures/ here.
set -euo pipefail

host="${TETHER_HOST:?set TETHER_HOST to the ssh name of the server}"
dest="${TETHER_CAPTURES:-tether/captures}"
src="${CAPTURES_DIR:-captures}"
cd "$(dirname "$0")/.."

if [ ! -d "$src" ]; then
    echo "No $src directory here; drain the band first." >&2
    exit 1
fi

# The worker container reads the files as its own user, so they must be readable.
# Symbolic modes: the rsync 2.6.9 that ships with macOS rejects numeric ones.
rsync -a --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r "$src/" "$host:$dest/"
echo "Copied to $host:$dest; the worker imports them within five minutes."
