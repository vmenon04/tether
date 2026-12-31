#!/usr/bin/env bash
# Backs up with the real age, opens the backup by hand as its README.txt says, and restores it.
# Used by CI after scripts/check_mac_services.sh. Don't run it on an install you use.
set -euo pipefail

root="$HOME/Library/Application Support/tether"
mac="$HOME/.local/bin/tether-mac"
disk="$(mktemp -d)"
name=20260101-080000-drain
mkdir "$root/captures/$name"
echo beats >"$root/captures/$name/notifications.jsonl"
touch -t 202601010800 "$root/captures/$name/notifications.jsonl" "$root/captures/$name"

"$mac" backup on "$disk" >"$disk/said"
words="$(awk 'found && NF { $1 = $1; gsub(" ", "-"); print; exit } /^Your recovery words/ { found = 1 }' "$disk/said")"
[ "$(tr '-' '\n' <<<"$words" | wc -l)" -eq 10 ]
"$mac" backup status
folder="$(ls -d "$disk/Tether Backup"/*)"
if grep -r "$words" "$folder"; then exit 1; fi
[ "$("$mac" backup words)" = "$(tr '-' ' ' <<<"$words")" ]
[ "$(stat -f %Lp "$root/recovery-words/"*)" = 600 ]
echo "ok: a recording is backed up, and the words are not in the backup"

export PATH="/opt/homebrew/bin:$PATH"
AGE_PASSPHRASE="$words" age -d -j batchpass "$folder/key.age" >"$disk/key"
age -d -i "$disk/key" "$folder/captures/$name.tar.gz.age" | tar -xz -C "$disk"
diff -r "$root/captures/$name" "$disk/$name"
age -d -i "$disk/key" "$folder/settings.json.age" | grep -q '"HR_MAX_ESTIMATE": "180"'
if AGE_PASSPHRASE=wrong age -d -j batchpass "$folder/key.age" 2>/dev/null; then exit 1; fi
echo "ok: the words open it without Tether, and wrong ones don't"

mv "$disk/Tether Backup" "$disk/unplugged"
if "$mac" backup; then exit 1; fi
[ ! -e "$disk/Tether Backup" ]
mv "$disk/unplugged" "$disk/Tether Backup"

# As on a new Mac: nothing recorded, and other settings.
"$mac" backup off
mv "$root/captures/$name" "$disk/original"
sed -i '' 's/^HR_MAX_ESTIMATE=.*/HR_MAX_ESTIMATE=170/' "$root/tether.env"
if "$mac" restore "$disk" <<<"${words%-*}"; then exit 1; fi
tr '-' ' ' <<<"$words" | "$mac" restore "$disk"
diff -r "$disk/original" "$root/captures/$name"
grep -q '^HR_MAX_ESTIMATE=180$' "$root/tether.env"
"$mac" status | tee "$disk/status"
if grep -q "not loaded" "$disk/status"; then exit 1; fi
"$mac" backup
"$mac" restore "$disk/Tether Backup/"* --json <<<"$words" | tail -n 1 | grep -q '"added": 0' # as the app does
echo "ok: a restore brings the recordings and settings back, and backups go on"

"$mac" backup off
[ -e "$folder/captures/$name.tar.gz.age" ]
rm -r "$root/captures/$name" "$disk"
echo "ok: a missing folder is reported, and turning backups off deletes nothing"
