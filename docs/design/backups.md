# Backups on a Mac

Status: proposal, 2026-12-31. Nothing is built.

The band keeps about three weeks of history. Everything older exists only on the Mac, so a lost or broken Mac loses it. Tether will copy each recording, encrypted, to a folder the person chooses. With a recovery key, another Mac can get everything back.

## What the person sees

### Turning it on

After the first night, and later from the dropdown, the app offers **Back up**. It is optional.

1. **Choose a folder.** iCloud Drive, another cloud folder or an external disk. Tether warns if the folder is on the Mac's own disk and isn't synced, because it would be lost with the Mac.
2. **Save your recovery key.** Tether makes the key and shows it, with buttons to copy, print or save it. The text says: "Without this key, nobody can open your backups, including us. Keep it somewhere other than this Mac, such as a password manager."
3. **Type its last six characters.** This shows that it was saved.

The first backup then starts.

### Every day

Nothing. Each recording is copied after the band has been read. The dropdown says when the last backup was made.

| Problem | Message |
| --- | --- |
| No backup for 3 days, and there is something to copy | "Not backed up since Monday. Is the disk connected?" |
| The folder is gone | "The backup folder can't be found." Button: Choose a folder |
| No space | "The backup folder is full." |

### Getting it back

On a new Mac, install Tether and choose **Restore from a backup** on the first setup screen. Choose the folder and paste the key. Tether copies the recordings back, computes the nights again and carries on backing up to the same folder. Then pair the band.

`tether-mac restore <folder>` does the same in Terminal. Restoring onto a Mac that has data adds what is missing and replaces nothing.

### Losing the key

If the Mac still works, nothing is lost: choose **Make a new key**. Tether starts a new backup of everything. The old one can't be opened and can be deleted.

If the Mac and the key are both lost, the data is gone. There is no way around this, and the app says so when it shows the key.

## What is copied

- **Every recording** in `captures/`. The database is computed from these, so it isn't copied.
- **The settings that change the results:** time zone, estimated maximum heart rate, and whether the WHOOP app is still used. Not the passwords, which every install makes for itself.

```text
Tether Backup/
  README.txt                     what this is, and how to open it without Tether
  <first characters of the public key>/
    settings.json.age
    captures/
      20261221-202413-drain.tar.gz.age
```

Each recording becomes one file, which is written once and never changed. That suits cloud folders, which handle a changing file badly. Tether never deletes from the backup, so a fault on the Mac can't empty it.

A recording is copied once no drain is writing it. It is encrypted into a temporary file on the Mac, copied under a temporary name, read back and compared, and only then given its real name. A half-copied file is never taken for a backup.

Anyone who can see the folder can read the file names, so when the band was read, and the sizes. They can't read anything inside.

## Encryption

[age](https://github.com/FiloSottile/age), a small and widely used tool for encrypting files. Homebrew installs it when backups are turned on.

age works with a pair of keys. The Mac keeps the public one, which can only encrypt. The other is the recovery key, which Tether shows once and doesn't keep. So a program that reads Tether's settings can't open the backups.

If Tether no longer exists, two commands still open a backup:

```sh
age -d -i key.txt 20261221-202413-drain.tar.gz.age > recording.tar.gz
tar -xzf recording.tar.gz
```

| Alternative | Why not |
| --- | --- |
| A password the person picks | Easier to remember, but people pick weak ones, and age's makers advise against it for automatic use. |
| Keep the key in the Mac's keychain | It would be lost with the Mac, just when it is needed. |
| restic | A good backup program, but its password has to stay on the Mac, and its folder can't be opened without restic. |
| An encrypted disk image | Built into macOS, but it changes all the time, and a sync that stops half-way can damage it. |
| Only recommend Time Machine | Fine where it is used. Many people don't, and it isn't in the cloud. |

## How it runs

`tether-mac backup` does the work, with Python's standard library and `age`. The app starts it after each drain and once a day, so macOS asks for access to the folder in Tether's name. It uses its own lock and doesn't touch the band.

A drain that is due goes ahead during a backup. An update waits for a backup to finish, as it does for a drain.

## Tested

On 2026-12-31, on macOS 14.4.1, with 71 recordings made over 40 days and a temporary key:

| Question | Result |
| --- | --- |
| How big is a backup? | 1.2 GB became 205 MB, a sixth. At 10 GB of recordings a year, that is under 2 GB. |
| How long does it take? | 6 seconds for everything; 4 seconds to get it back |
| Does it come back the same? | Yes, every file |
| What about a damaged file, or the wrong key? | Both are refused |

## Not tested

- How long it takes to compute a year of nights again.
- Whether macOS asks again for the folder after an update of the app, and on macOS 15.
- A folder whose files iCloud has moved off the Mac to save space. Tether looks only at names and sizes, which should not download them.

## Plan

| # | Pull request | |
| --- | --- | --- |
| 1 | `feat(mac-app): back up recordings, encrypted, to a folder` | `tether-mac backup`, and the settings it needs |
| 2 | `feat(mac-app): restore a backup` | `tether-mac restore`. CI backs up, uninstalls with the data, installs again, restores, and compares |
| 3 | `feat(mac-app): set up backups and restore in the app` | Screens approved from pictures first |

[Privacy](../privacy.md) and the Mac guide change with the pull request they describe. Docker keeps `scripts/backup.sh`.
